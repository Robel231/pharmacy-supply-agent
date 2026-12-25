import { Fragment, useMemo } from "react";
import { parseMarkdown, type Align, type Block, type Inline } from "@/lib/markdown";
import { cn } from "@/lib/utils";

const ALIGN: Record<Align, string> = { left: "text-left", right: "text-right tnum", center: "text-center" };

/** An order number, a date or an amount: kept on one line in a table, which scrolls sideways if it must. */
function isShort(cell: Inline[]): boolean {
  return cell.length <= 1 && cell.every((x) => "v" in x && x.v.length <= 16);
}

function Inlines({ of }: { of: Inline[] }) {
  return of.map((x, i) => {
    switch (x.t) {
      case "text":
        return <Fragment key={i}>{x.v}</Fragment>;
      case "br":
        return <br key={i} />;
      case "strong":
        return <strong key={i} className="font-semibold"><Inlines of={x.c} /></strong>;
      case "em":
        return <em key={i}><Inlines of={x.c} /></em>;
      case "code":
        return <code key={i} className="rounded bg-subtle px-1 py-px font-mono text-[0.9em]">{x.v}</code>;
      case "link": // shown, never followed: see lib/markdown.ts
        return <span key={i}><Inlines of={x.c} />{x.address && <span className="text-muted-foreground"> ({x.address})</span>}</span>;
      case "image":
        return <span key={i} className="text-muted-foreground">[image{x.alt && `: ${x.alt}`}]</span>;
    }
  });
}

function Blocks({ of }: { of: Block[] }) {
  return of.map((b, i) => {
    switch (b.t) {
      case "p":
        return <p key={i}><Inlines of={b.c} /></p>;
      case "heading":
        return <p key={i} role="heading" aria-level={Math.min(b.level + 2, 6)} className={cn("pt-1 font-semibold", b.level <= 2 && "text-[14.5px]")}><Inlines of={b.c} /></p>;
      case "rule":
        return <hr key={i} />;
      case "quote":
        return <blockquote key={i} className="space-y-2 border-l-2 pl-3 text-muted-foreground"><Blocks of={b.c} /></blockquote>;
      case "code":
        return <pre key={i} className="overflow-x-auto rounded-md border bg-subtle px-3 py-2 font-mono text-xs leading-relaxed scrollbar-thin">{b.v}</pre>;
      case "list": {
        const List = b.ordered ? "ol" : "ul";
        return (
          <List key={i} start={b.ordered ? b.start : undefined} className={cn("space-y-1 pl-5 marker:text-muted-foreground", b.ordered ? "list-decimal" : "list-disc")}>
            {b.items.map((item, j) => (
              <li key={j} className="space-y-1 pl-0.5"><Blocks of={item} /></li>
            ))}
          </List>
        );
      }
      case "table":
        return (
          <div key={i} className="overflow-x-auto rounded-md border scrollbar-thin">
            <table className="w-full text-[13px] wrap-normal">
              <thead className="border-b bg-subtle text-xs text-muted-foreground">
                <tr>
                  {b.head.map((c, j) => (
                    <th key={j} scope="col" className={cn("px-3 py-1.5 font-medium whitespace-nowrap", ALIGN[b.align[j]])}><Inlines of={c} /></th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y">
                {b.rows.map((row, j) => (
                  <tr key={j}>
                    {row.map((c, k) => (
                      <td key={k} className={cn("px-3 py-1.5 align-top", ALIGN[b.align[k]], isShort(c) && "whitespace-nowrap")}><Inlines of={c} /></td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
    }
  });
}

/** Markdown from the model as React elements. It cannot produce raw HTML, a link to follow or an image to load. */
export function Markdown({ text, className }: { text: string; className?: string }) {
  const parsed = useMemo(() => parseMarkdown(text), [text]);
  return <div className={cn("space-y-2.5 wrap-anywhere", className)}><Blocks of={parsed} /></div>;
}
