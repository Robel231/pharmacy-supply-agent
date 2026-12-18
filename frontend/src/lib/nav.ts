import {
  Bot,
  BookCheck,
  CalendarClock,
  ClipboardList,
  FlaskConical,
  Inbox,
  LayoutDashboard,
  type LucideIcon,
  PackageSearch,
  ScanLine,
  Settings,
  ShoppingCart,
  Truck,
} from "lucide-react";

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Short line for page headers and the mobile "more" sheet. */
  description: string;
  ownerOnly?: boolean;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

export const NAV: NavGroup[] = [
  {
    label: "Overview",
    items: [
      {
        href: "/",
        label: "Dashboard",
        icon: LayoutDashboard,
        description: "Risk by branch, cash plan, savings and alerts",
      },
      {
        href: "/approvals",
        label: "Approvals",
        icon: Inbox,
        description: "Actions the policy engine is holding for a decision",
      },
    ],
  },
  {
    label: "Buying",
    items: [
      {
        href: "/plan",
        label: "Buying plan",
        icon: ShoppingCart,
        description: "This week's optimised order under the cash budget",
      },
      {
        href: "/orders",
        label: "Orders",
        icon: ClipboardList,
        description: "Purchase orders by state, with events and emails",
      },
      {
        href: "/suppliers",
        label: "Suppliers",
        icon: Truck,
        description: "Scorecards, quotes and negotiation history",
      },
    ],
  },
  {
    label: "Stock",
    items: [
      {
        href: "/inventory",
        label: "Inventory",
        icon: PackageSearch,
        description: "Products, batches and demand forecasts per branch",
      },
      {
        href: "/receiving",
        label: "Receiving",
        icon: ScanLine,
        description: "Invoice photo, extracted lines and the three-way match",
      },
      {
        href: "/expiry",
        label: "Expiry & recalls",
        icon: CalendarClock,
        description: "Batches at risk of expiring, return deadlines and recall hits",
      },
    ],
  },
  {
    label: "Insight",
    items: [
      {
        href: "/backtest",
        label: "Backtest",
        icon: FlaskConical,
        description: "The agent against a habit-based pharmacist over 90 days",
        ownerOnly: true,
      },
      {
        href: "/chat",
        label: "Ask the agent",
        icon: Bot,
        description: "Questions answered from the plan, scorecards and audit log",
      },
      {
        href: "/audit",
        label: "Audit log",
        icon: BookCheck,
        description: "Every action: inputs, reasoning, policy decision and approver",
        ownerOnly: true,
      },
    ],
  },
  {
    label: "Admin",
    items: [
      {
        href: "/settings",
        label: "Settings",
        icon: Settings,
        description: "Budget, service levels, autonomy and limits",
        ownerOnly: true,
      },
    ],
  },
];

export const NAV_ITEMS: NavItem[] = NAV.flatMap((g) => g.items);

/** The four destinations in the phone tab bar; everything else is under "More". */
export const MOBILE_PRIMARY = ["/", "/approvals", "/plan", "/orders"];

export function navItemFor(pathname: string): NavItem | undefined {
  if (pathname === "/") return NAV_ITEMS[0];
  return NAV_ITEMS.filter((i) => i.href !== "/" && pathname.startsWith(i.href)).sort(
    (a, b) => b.href.length - a.href.length,
  )[0];
}

export function isActive(href: string, pathname: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}
