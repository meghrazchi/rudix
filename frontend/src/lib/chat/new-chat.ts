"use client";

import { useEffect } from "react";

const NEW_CHAT_EVENT = "rudix:new-chat";

/**
 * "New chat" is a link to /chat. When that page is already open the address
 * does not change, so the page also listens to this event and starts over.
 */
export function announceNewChat(): void {
  window.dispatchEvent(new Event(NEW_CHAT_EVENT));
}

export function useNewChatRequest(onNewChat: () => void): void {
  useEffect(() => {
    window.addEventListener(NEW_CHAT_EVENT, onNewChat);
    return () => window.removeEventListener(NEW_CHAT_EVENT, onNewChat);
  }, [onNewChat]);
}
