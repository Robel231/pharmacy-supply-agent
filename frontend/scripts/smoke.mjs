#!/usr/bin/env node
// Visit every route in headless Chrome at phone (390 px) and desktop widths, in light
// and dark, and fail on script errors, React warnings, horizontal overflow or a
// broken page. Screenshots go to smoke-output/.
//
//   npm run dev            # in another terminal (or point SMOKE_URL at a running app)
//   npm run smoke
//
// Env: SMOKE_URL (default http://localhost:3077), CHROME_PATH (default google-chrome).
import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const base = (process.env.SMOKE_URL ?? "http://localhost:3077").replace(/\/$/, "");
const chrome = process.env.CHROME_PATH ?? "/usr/bin/google-chrome";
const out = resolve(fileURLToPath(new URL("..", import.meta.url)), "smoke-output");
mkdirSync(out, { recursive: true });

const ROUTES = [
  "/login",
  "/",
  "/approvals",
  "/plan",
  "/orders",
  "/orders/1",
  "/suppliers",
  "/suppliers/1",
  "/inventory",
  "/receiving",
  "/expiry",
  "/backtest",
  "/chat",
  "/audit",
  "/settings",
  "/styleguide",
];
const VIEWPORTS = [
  { name: "phone", width: 390, height: 844, isMobile: true, hasTouch: true, deviceScaleFactor: 2 },
  { name: "desktop", width: 1440, height: 900, deviceScaleFactor: 1 },
];
const THEMES = ["light", "dark"];

// The browser logs every 4xx/5xx response as a console error. Those are API answers
// (e.g. 404 while an endpoint does not exist yet), reported separately, not app errors.
const NETWORK_LOG = /^Failed to load resource/;

const browser = await puppeteer.launch({ executablePath: chrome, headless: true, args: ["--no-sandbox"] });
const failures = [];
const apiAnswers = new Map();

try {
  for (const theme of THEMES) {
    for (const vp of VIEWPORTS) {
      const page = await browser.newPage();
      await page.setViewport(vp);
      await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: theme }]);
      for (const route of ROUTES) {
        const problems = [];
        const onConsole = (msg) => {
          const type = msg.type();
          const text = msg.text();
          if ((type === "error" || type === "warn") && !NETWORK_LOG.test(text)) problems.push(`console.${type}: ${text}`);
        };
        const onError = (err) => problems.push(`pageerror: ${err.message}`);
        const onResponse = (res) => {
          const url = new URL(res.url());
          if (url.origin === base && (url.pathname.startsWith("/api/") || url.pathname === "/healthz")) {
            apiAnswers.set(`${res.request().method()} ${url.pathname}`, res.status());
          }
        };
        page.on("console", onConsole);
        page.on("pageerror", onError);
        page.on("response", onResponse);

        const res = await page.goto(base + route, { waitUntil: "networkidle0", timeout: 60_000 });
        if (!res || res.status() >= 400) problems.push(`HTTP ${res?.status()}`);
        await new Promise((r) => setTimeout(r, 400));

        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        if (overflow > 1) problems.push(`horizontal overflow of ${overflow}px`);
        const hasH1 = await page.$("h1");
        if (!hasH1) problems.push("no <h1> rendered");

        const file = `${theme}-${vp.name}${route === "/" ? "-dashboard" : route.replace(/\//g, "-")}.png`;
        await page.screenshot({ path: join(out, file), fullPage: true });

        page.off("console", onConsole);
        page.off("pageerror", onError);
        page.off("response", onResponse);
        const tag = `${theme.padEnd(5)} ${vp.name.padEnd(7)} ${route}`;
        if (problems.length) {
          failures.push({ tag, problems });
          console.log(`FAIL ${tag}\n  ${problems.join("\n  ")}`);
        } else {
          console.log(`ok   ${tag}`);
        }
      }
      await page.close();
    }
  }
} finally {
  await browser.close();
}

console.log("\nAPI answers seen through the proxy:");
for (const [op, status] of [...apiAnswers].sort()) console.log(`  ${status}  ${op}`);
console.log(`\nScreenshots in ${out}`);
if (failures.length) {
  console.log(`\n${failures.length} page view(s) failed.`);
  process.exit(1);
}
console.log("\nAll page views clean.");
