#!/usr/bin/env node
// Visit every route in headless Chrome at phone (390 px) and desktop widths, in light
// and dark, and fail on script errors, React warnings, horizontal overflow or a
// broken page. Screenshots go to smoke-output/.
//
//   npm run dev            # in another terminal (or point SMOKE_URL at a running app)
//   npm run smoke
//
// Env: SMOKE_URL or --url (default http://localhost:3077), CHROME_PATH (default google-chrome),
// SMOKE_EMAIL and SMOKE_PASSWORD, or --email/--password (a demo user; without them
// pages are visited signed out),
// SMOKE_ORDER and SMOKE_SUPPLIER, or --order/--supplier (ids for the detail pages, default 1),
// SMOKE_STOCK or --stock (product and branch id of the stock page, default 1/1).
import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const base = (cliArg("url") ?? process.env.SMOKE_URL ?? "http://localhost:3077").replace(/\/$/, "");
const chrome = process.env.CHROME_PATH ?? "/usr/bin/google-chrome";
const out = resolve(fileURLToPath(new URL("..", import.meta.url)), "smoke-output");
mkdirSync(out, { recursive: true });

function cliArg(name) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 ? process.argv[i + 1] : undefined;
}

const ROUTES = [
  "/login",
  "/",
  "/approvals",
  "/plan",
  "/orders",
  `/orders/${cliArg("order") ?? process.env.SMOKE_ORDER ?? "1"}`,
  "/suppliers",
  `/suppliers/${cliArg("supplier") ?? process.env.SMOKE_SUPPLIER ?? "1"}`,
  "/inventory",
  `/inventory/${cliArg("stock") ?? process.env.SMOKE_STOCK ?? "1/1"}`,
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

// Sign in once (the session cookie is shared by every page of the browser), so the
// app pages render with real data instead of redirecting to /login.
async function signIn() {
  const email = cliArg("email") ?? process.env.SMOKE_EMAIL;
  const password = cliArg("password") ?? process.env.SMOKE_PASSWORD;
  if (!email || !password) {
    console.log("SMOKE_EMAIL / SMOKE_PASSWORD not set: visiting pages signed out.\n");
    return;
  }
  const page = await browser.newPage();
  await page.goto(`${base}/login`, { waitUntil: "networkidle0", timeout: 60_000 });
  const status = await page.evaluate(
    async (body) =>
      (await fetch("/api/v1/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body })).status,
    JSON.stringify({ email, password }),
  );
  await page.close();
  if (status !== 200) throw new Error(`sign-in as ${email} answered ${status}`);
  console.log(`Signed in as ${email}.\n`);
}

try {
  await signIn();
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
