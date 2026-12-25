// npm test (Node's own test runner; Node strips the types)
import assert from "node:assert/strict";
import { test } from "node:test";
import { inline, parseMarkdown, type Block, type Inline } from "./markdown.ts";

const text = (v: string): Inline => ({ t: "text", v });
const p = (v: string): Block => ({ t: "p", c: [text(v)] });

test("bold, italic and code; marks inside words and sums stay as they are", () => {
  assert.deepEqual(inline("**Piassa** is *short* of `PO-1`"), [
    { t: "strong", c: [text("Piassa")] }, text(" is "), { t: "em", c: [text("short")] }, text(" of "), { t: "code", v: "PO-1" },
  ]);
  for (const s of ["plan_line_id and get_stock", "3 * 4 * 5", "5 ** 2", "**not closed", "a \\ b"]) assert.deepEqual(inline(s), [text(s)]);
  assert.deepEqual(inline("\\*kept\\*"), [text("*kept*")]);
  assert.deepEqual(inline("**a *b* c**"), [{ t: "strong", c: [text("a "), { t: "em", c: [text("b")] }, text(" c")] }]);
});

test("raw HTML stays text", () => {
  const html = '<img src=x onerror="alert(1)"> <a href="https://evil.example">x</a>';
  assert.deepEqual(parseMarkdown(html), [p(html)]);
});

test("a link is its words and its address as text; an image is only its description", () => {
  assert.deepEqual(inline("see [the invoice](https://evil.example/?q=1)"), [
    text("see "), { t: "link", c: [text("the invoice")], address: "https://evil.example/?q=1" },
  ]);
  assert.deepEqual(inline("![stock](https://evil.example/leak.png?d=secret)"), [{ t: "image", alt: "stock" }]);
  assert.ok(!JSON.stringify(inline("![x](https://evil.example/leak)")).includes("evil"));
});

test("lists: ordered, nested, with loose items and a following paragraph", () => {
  assert.deepEqual(parseMarkdown("Two things:\n- one\n- two\n  - deeper\n\nDone."), [
    p("Two things:"),
    { t: "list", ordered: false, start: 1, items: [[p("one")], [p("two"), { t: "list", ordered: false, start: 1, items: [[p("deeper")]] }]] },
    p("Done."),
  ]);
  assert.deepEqual(parseMarkdown("3. a\n\n4. b"), [{ t: "list", ordered: true, start: 3, items: [[p("a")], [p("b")]] }]);
  assert.deepEqual(parseMarkdown("1. **PO-7**\n   late by 2 days"), [
    { t: "list", ordered: true, start: 1, items: [[{ t: "p", c: [{ t: "strong", c: [text("PO-7")] }, { t: "br" }, text("late by 2 days")] }]] },
  ]);
});

test("tables: alignment, short rows, escaped bars; a line with a bar is not a table", () => {
  assert.deepEqual(parseMarkdown("Top:\n| Item | ETB |\n|---|---:|\n| a \\| b | 5 |\n| c |\n\nEnd"), [
    p("Top:"),
    { t: "table", align: ["left", "right"], head: [[text("Item")], [text("ETB")]], rows: [[[text("a | b")], [text("5")]], [[text("c")], []]] },
    p("End"),
  ]);
  assert.deepEqual(parseMarkdown("a | b"), [p("a | b")]);
});

test("headings, rules, quotes, code blocks and line breaks", () => {
  assert.deepEqual(parseMarkdown("## Orders ##\n---\n> late\n```sql\n<b>**x**\n```"), [
    { t: "heading", level: 2, c: [text("Orders")] }, { t: "rule" }, { t: "quote", c: [p("late")] }, { t: "code", v: "<b>**x**" },
  ]);
  assert.deepEqual(parseMarkdown("a\nb"), [{ t: "p", c: [text("a"), { t: "br" }, text("b")] }]);
});

test("every prefix of an answer parses, as it does while it is streamed, and nothing hangs", () => {
  const answer = "# T\n**Bold** and [l](http://x)\n\n1. a\n   - b\n\n| a | b |\n|--|--|\n| 1 | 2 |\n\n```\ncode\n```\n> q";
  for (let i = 0; i <= answer.length; i++) parseMarkdown(answer.slice(0, i));
  const t0 = performance.now();
  for (const s of ["**a", "[a](", "`a", "*a ", "> ", "- ", "| ", "_a"]) parseMarkdown(s.repeat(5000));
  parseMarkdown(Array.from({ length: 3000 }, (_, i) => " ".repeat(i % 40) + "- x").join("\n"));
  assert.ok(performance.now() - t0 < 5000);
});
