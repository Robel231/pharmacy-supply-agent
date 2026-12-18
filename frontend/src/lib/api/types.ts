import type { components } from "./schema";

/** Short names for the API's response models (generated, never hand-written). */
type S = components["schemas"];
export type Me = S["Me"];
export type ActionOut = S["ActionOut"];
export type ActionDetail = S["ActionDetail"];
export type BriefingOut = S["BriefingOut"];
export type PlanRunOut = S["PlanRunOut"];
export type PlanRunSummary = S["PlanRunSummary"];
export type PlanLine = S["PlanLine"];
export type PlanTransfer = S["PlanTransfer"];
export type DeferredLine = S["DeferredLine"];
export type OrderOut = S["OrderOut"];
export type OrderDetail = S["OrderDetail"];
export type MailOut = S["MailOut"];
export type SupplierOut = S["SupplierOut"];
export type RFQOut = S["RFQOut"];
export type ChatOut = S["ChatOut"];
export type ToolCallOut = S["ToolCallOut"];
export type AuditOut = S["AuditOut"];
export type SettingsOut = S["SettingsOut"];
export type SettingsIn = S["SettingsIn"];
export type TransferOrderOut = S["TransferOrderOut"];
