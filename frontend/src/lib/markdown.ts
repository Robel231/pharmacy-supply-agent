/**
 * The part of Markdown a chat answer uses, parsed to plain data: paragraphs, headings,
 * lists (nested), tables, quotes, code, bold and italic.
 *
 * The text comes from a model that has read supplier emails, so it is not trusted. There
 * is no raw HTML node (tags stay text), a link keeps its address only as text to show,
 * and an image keeps only its description: nothing here can make the browser load or
 * open an address.
 */
export type Inline =
  | { t: "text" | "code"; v: string }
  | { t: "strong" | "em"; c: Inline[] }
  | { t: "link"; c: Inline[]; address: string }
  | { t: "image"; alt: string }
  | { t: "br" };

export type Align = "left" | "right" | "center";

export type Block =
  | { t: "p"; c: Inline[] }
  | { t: "heading"; level: number; c: Inline[] }
  | { t: "list"; ordered: boolean; start: number; items: Block[][] }
  | { t: "table"; align: Align[]; head: Inline[][]; rows: Inline[][][] }
  | { t: "quote"; c: Block[] }
  | { t: "code"; v: string }
  | { t: "rule" };

const MAX_DEPTH = 6;
const MAX_INLINE = 20_000; // a longer paragraph is shown as it is

const FENCE = /^ {0,3}(`{3,}|~{3,})/;
const HEADING = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const RULE = /^ {0,3}([-*_])(?:\s*\1){2,}\s*$/;
const QUOTE = /^ {0,3}>\s?/;
const ITEM = /^(\s*)(?:([-*+•])|(\d{1,9})[.)])(\s+)(?=\S)/;
const DIVIDER = /^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$/;

const blank = (line: string) => line.trim() === "";
const indentOf = (line: string) => line.length - line.trimStart().length;

export function parseMarkdown(text: string): Block[] {
  return blocks(text.replace(/\r\n?/g, "\n").replace(/\t/g, "    ").split("\n"), 0);
}

function startsTable(lines: string[], i: number): boolean {
  const next = lines[i + 1];
  if (!lines[i].includes("|") || next === undefined || !next.includes("-") || !DIVIDER.test(next)) return false;
  return cells(next).length === cells(lines[i]).length;
}

function startsBlock(lines: string[], i: number): boolean {
  const l = lines[i];
  return FENCE.test(l) || HEADING.test(l) || RULE.test(l) || QUOTE.test(l) || ITEM.test(l) || startsTable(lines, i);
}

function blocks(lines: string[], depth: number): Block[] {
  if (depth > MAX_DEPTH) return [{ t: "p", c: [{ t: "text", v: lines.join("\n") }] }];
  const out: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (blank(line)) {
      i++;
      continue;
    }
    const fence = FENCE.exec(line);
    if (fence) {
      const body: string[] = [];
      for (i++; i < lines.length && !lines[i].trim().startsWith(fence[1]); i++) body.push(lines[i]);
      i++; // the closing fence, or past the end while the answer is still being written
      out.push({ t: "code", v: body.join("\n") });
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      out.push({ t: "heading", level: heading[1].length, c: inline(heading[2]) });
      i++;
      continue;
    }
    if (RULE.test(line)) {
      out.push({ t: "rule" });
      i++;
      continue;
    }
    if (QUOTE.test(line)) {
      const body: string[] = [];
      for (; i < lines.length && QUOTE.test(lines[i]); i++) body.push(lines[i].replace(QUOTE, ""));
      out.push({ t: "quote", c: blocks(body, depth + 1) });
      continue;
    }
    if (startsTable(lines, i)) {
      const align = cells(lines[i + 1]).map(alignment);
      const head = cells(lines[i]).map(inline);
      const rows: Inline[][][] = [];
      for (i += 2; i < lines.length && !blank(lines[i]) && lines[i].includes("|"); i++) {
        const row = cells(lines[i]).slice(0, head.length).map(inline);
        while (row.length < head.length) row.push([]);
        rows.push(row);
      }
      out.push({ t: "table", align, head, rows });
      continue;
    }
    if (ITEM.test(line)) {
      const [list, next] = readList(lines, i, depth);
      out.push(list);
      i = next;
      continue;
    }
    const body = [line.trim()];
    for (i++; i < lines.length && !blank(lines[i]) && !startsBlock(lines, i); i++) body.push(lines[i].trim());
    out.push({ t: "p", c: inline(body.join("\n")) });
  }
  return out;
}

function readList(lines: string[], from: number, depth: number): [Block, number] {
  const first = ITEM.exec(lines[from])!;
  const ordered = first[3] !== undefined;
  const base = first[1].length;
  const items: Block[][] = [];
  let i = from;
  while (i < lines.length) {
    const m = ITEM.exec(lines[i]);
    if (!m || (m[3] !== undefined) !== ordered || m[1].length > base + 1 || m[1].length < base) break;
    const body = [lines[i].slice(m[0].length)];
    // What is indented further than the marker belongs to the item; so does a plain line right after it.
    for (i++; i < lines.length; i++) {
      if (blank(lines[i])) {
        const next = lines.slice(i + 1).find((l) => !blank(l));
        if (next === undefined || indentOf(next) <= base + 1) break;
        body.push("");
      } else if (indentOf(lines[i]) > base + 1) {
        body.push(lines[i].slice(Math.min(indentOf(lines[i]), m[0].length)));
      } else if (!startsBlock(lines, i) && !blank(lines[i - 1])) {
        body.push(lines[i].trim());
      } else break;
    }
    items.push(blocks(body, depth + 1));
    while (i < lines.length && blank(lines[i]) && ITEM.test(lines.slice(i).find((l) => !blank(l)) ?? "")) i++;
  }
  return [{ t: "list", ordered, start: ordered ? Number(first[3]) : 1, items }, i];
}

function cells(line: string): string[] {
  const t = line.trim().replace(/^\|/, "").replace(/(?<!\\)\|$/, "");
  return t.split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
}

function alignment(divider: string): Align {
  if (divider.endsWith(":")) return divider.startsWith(":") ? "center" : "right";
  return "left";
}

const INLINE = new RegExp(
  [
    /\\([\\`*_{}[\]()#+\-.!|~>])/.source, // 1 escaped mark
    /(`+)(?!`)([\s\S]*?[^`])\2(?!`)/.source, // 2, 3 code
    /!\[([^\]\n]*)\]\([^()\s]*(?:\s[^()\n]*)?\)/.source, // 4 image
    /\[([^[\]\n]+)\]\(<?([^()\s>]*)>?(?:\s[^()\n]*)?\)/.source, // 5, 6 link
    /\*\*(?=\S)([\s\S]*?\S)\*\*(?!\*)/.source, // 7 bold
    /(?<!\w)__(?=\S)([\s\S]*?\S)__(?!\w)/.source, // 8 bold
    /\*(?=[^\s*])([^*]*?[^\s*])\*(?!\*)/.source, // 9 italic
    /(?<!\w)_(?=[^\s_])([^_]*?[^\s_])_(?!\w)/.source, // 10 italic
    /(\n)/.source, // 11
  ].join("|"),
  "g",
);

export function inline(text: string): Inline[] {
  if (text.length > MAX_INLINE) return [{ t: "text", v: text }];
  const out: Inline[] = [];
  const push = (v: string) => {
    const last = out.at(-1);
    if (last?.t === "text") last.v += v;
    else if (v) out.push({ t: "text", v });
  };
  let end = 0;
  for (const m of text.matchAll(INLINE)) {
    push(text.slice(end, m.index));
    end = m.index + m[0].length;
    if (m[1] !== undefined) push(m[1]);
    else if (m[3] !== undefined) out.push({ t: "code", v: m[3].trim() });
    else if (m[4] !== undefined) out.push({ t: "image", alt: m[4] });
    else if (m[5] !== undefined) out.push({ t: "link", c: inline(m[5]), address: m[6] });
    else if (m[7] !== undefined || m[8] !== undefined) out.push({ t: "strong", c: inline(m[7] ?? m[8]) });
    else if (m[9] !== undefined || m[10] !== undefined) out.push({ t: "em", c: inline(m[9] ?? m[10]) });
    else out.push({ t: "br" });
  }
  push(text.slice(end));
  return out;
}
