"use client";

import { useEffect, useRef } from "react";
import { usersCurrentUser } from "@/lib/api/gen/endpoints/users/users";

type EventHandler = (data: unknown, type: string) => void;

interface Options {
  /** Path relative to the API base. Defaults to "/api/v1/events/stream". */
  url?: string;
  /** Map of SSE event name to handler. The names and functions may change. */
  handlers: Record<string, EventHandler>;
  /**
   * Runs once when the stream is live again after a drop. The server does not
   * replay events, so refetch data that has no poll here.
   */
  onReconnect?: () => void;
  /** Pause subscription when false (e.g. tab off-screen). Defaults true. */
  enabled?: boolean;
}

interface Subscriber {
  handlers: Record<string, EventHandler>;
  onReconnect?: () => void;
}

/**
 * One connection for all subscribers of a URL. With HTTP/1.1, a browser opens
 * only six connections to a server, so each stream must not have an own one.
 */
class SharedStream {
  private readonly subscribers = new Set<Subscriber>();
  private readonly names = new Set<string>();
  private source: EventSource | null = null;
  private retryDelay = 1000;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private dropped = false;

  constructor(private readonly url: string) {}

  add(subscriber: Subscriber) {
    this.subscribers.add(subscriber);
    this.listen(subscriber);
    if (!this.source && !this.retryTimer) this.connect();
  }

  /** Listen to the event names of a subscriber that have no listener. */
  listen(subscriber: Subscriber) {
    for (const name of Object.keys(subscriber.handlers)) {
      if (this.names.has(name)) continue;
      this.names.add(name);
      if (this.source) this.bind(this.source, name);
    }
  }

  /** Returns true when the last subscriber is gone and the stream is closed. */
  remove(subscriber: Subscriber): boolean {
    this.subscribers.delete(subscriber);
    if (this.subscribers.size > 0) return false;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.source?.close();
    return true;
  }

  private bind(source: EventSource, name: string) {
    source.addEventListener(name, (event: MessageEvent) => {
      let payload: unknown = event.data;
      try {
        payload = JSON.parse(event.data);
      } catch {
        // Not JSON; pass the raw string through.
      }
      for (const subscriber of [...this.subscribers]) {
        subscriber.handlers[name]?.(payload, name);
      }
    });
  }

  private connect() {
    const source = new EventSource(this.url, { withCredentials: true });
    this.source = source;

    source.onopen = () => {
      this.retryDelay = 1000;
    };

    source.onerror = () => {
      if (this.source !== source) return;
      // CLOSED: the server refused the request. EventSource does not tell the
      // status, so send a usual request. A 401 there ends the session.
      if (source.readyState === 2) void usersCurrentUser().catch(() => {});
      this.dropped = true;
      source.close();
      this.source = null;
      // Backoff: 1s → 2s → 4s → 8s → 16s cap.
      this.retryTimer = setTimeout(() => {
        this.retryTimer = null;
        this.connect();
      }, this.retryDelay);
      this.retryDelay = Math.min(this.retryDelay * 2, 16000);
    };

    // `ready` and not `onopen`: the server subscribes just before `ready`, so
    // a refetch from here cannot miss an event.
    source.addEventListener("ready", () => {
      if (!this.dropped) return;
      this.dropped = false;
      for (const subscriber of [...this.subscribers]) subscriber.onReconnect?.();
    });

    for (const name of this.names) this.bind(source, name);
  }
}

const streams = new Map<string, SharedStream>();

/**
 * Subscribe to a server-sent event stream. All subscribers of a URL use one
 * connection. It reconnects with a delay that grows from 1s to 16s. Browser
 * EventSource handles ping comments transparently.
 *
 * Auth: relies on cookies (backend mounts cookie auth at
 * `/api/v1/auth/cookie`). `withCredentials` matches the API
 * client's `credentials: "include"` mode in `src/lib/api/fetch.ts`.
 */
export function useEventStream({
  url = "/api/v1/events/stream",
  handlers,
  onReconnect,
  enabled = true,
}: Options) {
  // One object for the life of the component, so new functions need no new
  // subscription.
  const subscriber = useRef<Subscriber>({ handlers, onReconnect }).current;
  subscriber.handlers = handlers;
  subscriber.onReconnect = onReconnect;
  const names = Object.keys(handlers).sort().join("\n");

  // The API client (`@/lib/api/fetch`) prefixes `NEXT_PUBLIC_API_URL`, so SSE
  // must hit the same origin to keep cookies in scope.
  const base = process.env.NEXT_PUBLIC_API_URL || "";
  const fullUrl = url.startsWith("http") ? url : `${base}${url}`;

  useEffect(() => {
    if (!enabled) return;
    let stream = streams.get(fullUrl);
    if (!stream) {
      stream = new SharedStream(fullUrl);
      streams.set(fullUrl, stream);
    }
    stream.add(subscriber);
    return () => {
      if (stream.remove(subscriber)) streams.delete(fullUrl);
    };
  }, [fullUrl, enabled, subscriber]);

  useEffect(() => {
    if (enabled) streams.get(fullUrl)?.listen(subscriber);
  }, [names, fullUrl, enabled, subscriber]);
}
