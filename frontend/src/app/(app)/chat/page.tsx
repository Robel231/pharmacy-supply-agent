import type { Metadata } from "next";
import { ChatWorkspace } from "./chat-workspace";

export const metadata: Metadata = { title: "Ask the agent" };

export default function ChatPage() {
  return <ChatWorkspace />;
}
