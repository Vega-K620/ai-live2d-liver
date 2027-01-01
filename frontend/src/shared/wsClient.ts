import type { WsEnvelope } from './protocol';

export type WsConnectionStatus = 'connecting' | 'connected' | 'disconnected';

type MessageHandler = (msg: WsEnvelope) => void;
type StatusHandler = (status: WsConnectionStatus) => void;

export function buildWsUrl(path: string): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}${path}`;
}

export class ReconnectingWsClient {
  private readonly path: string;
  private ws: WebSocket | null = null;
  private closed = false;
  private reconnectDelayMs = 800;
  private reconnectTimer: number | null = null;
  private heartbeatTimer: number | null = null;
  private readonly messageHandlers = new Set<MessageHandler>();
  private readonly statusHandlers = new Set<StatusHandler>();
  private status: WsConnectionStatus = 'disconnected';

  constructor(path: string) {
    this.path = path;
  }

  public getStatus(): WsConnectionStatus {
    return this.status;
  }

  public onMessage(handler: MessageHandler): () => void {
    this.messageHandlers.add(handler);
    return () => this.messageHandlers.delete(handler);
  }

  public onStatus(handler: StatusHandler): () => void {
    this.statusHandlers.add(handler);
    handler(this.status);
    return () => this.statusHandlers.delete(handler);
  }

  public connect(): void {
    if (this.closed) return;
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    this.setStatus('connecting');
    const url = buildWsUrl(this.path);
    const socket = new WebSocket(url);
    this.ws = socket;

    socket.onopen = () => {
      this.reconnectDelayMs = 800;
      this.setStatus('connected');
      this.startHeartbeat();
    };

    socket.onmessage = (event) => {
      try {
        const parsed = JSON.parse(String(event.data)) as WsEnvelope;
        if (parsed && typeof parsed.type === 'string') {
          for (const handler of this.messageHandlers) {
            handler(parsed);
          }
        }
      } catch {
        // Ignore malformed messages
      }
    };

    socket.onerror = () => {
      // onclose will trigger reconnect
    };

    socket.onclose = () => {
      this.stopHeartbeat();
      if (this.ws === socket) {
        this.ws = null;
      }
      this.setStatus('disconnected');
      if (!this.closed) {
        this.scheduleReconnect();
      }
    };
  }

  public send(type: string, payload: Record<string, unknown> = {}): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return false;
    }
    const envelope: WsEnvelope = {
      type,
      ts: Date.now(),
      payload,
    };
    this.ws.send(JSON.stringify(envelope));
    return true;
  }

  public close(): void {
    this.closed = true;
    this.stopHeartbeat();
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
    this.setStatus('disconnected');
  }

  private setStatus(next: WsConnectionStatus): void {
    if (this.status === next) return;
    this.status = next;
    for (const handler of this.statusHandlers) {
      handler(next);
    }
  }

  private startHeartbeat(): void {
    this.stopHeartbeat();
    this.heartbeatTimer = window.setInterval(() => {
      this.send('ping');
    }, 20000);
  }

  private stopHeartbeat(): void {
    if (this.heartbeatTimer !== null) {
      window.clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer !== null) return;
    const delay = this.reconnectDelayMs;
    this.reconnectDelayMs = Math.min(6000, Math.round(this.reconnectDelayMs * 1.5));
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }
}
