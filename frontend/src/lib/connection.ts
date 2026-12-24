import { parseRow, type Reply, type Request, type Row, type ServerMessage } from "./protocol";

export type LinkStatus = "connecting" | "open" | "lost";

/** Acknowledge every few rows; the server allows 32 unacknowledged ones. */
const ACK_EVERY = 4;
const RETRY_MS = [250, 500, 1000, 2000, 4000];

export class RequestError extends Error {
  constructor(
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

interface Handlers {
  row(row: Row): void;
  message(message: Exclude<ServerMessage, Reply>): void;
  status(status: LinkStatus): void;
}

/** The WebSocket to the server; reconnects by itself. */
export class Connection {
  private ws: WebSocket | null = null;
  private nextId = 1;
  private attempts = 0;
  private unacked = 0;
  private closed = false;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private waiting = new Map<number, { resolve: () => void; reject: (e: Error) => void }>();

  constructor(
    private readonly url: string,
    private readonly on: Handlers,
  ) {
    this.connect();
  }

  private connect(): void {
    const ws = new WebSocket(this.url);
    this.ws = ws;
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      this.attempts = 0;
      this.unacked = 0;
      this.on.status("open");
    };
    ws.onmessage = ({ data }: MessageEvent<string | ArrayBuffer>) => {
      if (typeof data !== "string") this.receiveRow(data);
      else this.receiveJson(JSON.parse(data) as ServerMessage);
    };
    ws.onclose = () => {
      for (const { reject } of this.waiting.values()) {
        reject(new RequestError("disconnected", "The connection to radiokit was lost."));
      }
      this.waiting.clear();
      if (this.closed) return;
      this.on.status("lost");
      const delay = RETRY_MS[Math.min(this.attempts++, RETRY_MS.length - 1)]!;
      this.timer = setTimeout(() => this.connect(), delay);
    };
  }

  private receiveRow(data: ArrayBuffer): void {
    const row = parseRow(data);
    if (!row) return;
    this.on.row(row);
    if (++this.unacked >= ACK_EVERY) {
      this.unacked = 0;
      this.ws?.send(JSON.stringify({ cmd: "ack", seq: row.seq }));
    }
  }

  private receiveJson(message: ServerMessage): void {
    if (message.type !== "reply") {
      this.on.message(message);
      return;
    }
    const request = message.id === null ? undefined : this.waiting.get(message.id);
    if (message.id === null || !request) return;
    this.waiting.delete(message.id);
    if (message.ok) request.resolve();
    else request.reject(new RequestError(message.error?.code ?? "", message.error?.message ?? ""));
  }

  /** Send a command; rejects with {@link RequestError} if the server refuses it. */
  request(command: Request): Promise<void> {
    if (this.ws?.readyState !== WebSocket.OPEN) {
      return Promise.reject(new RequestError("disconnected", "Not connected to radiokit."));
    }
    const id = this.nextId++;
    this.ws.send(JSON.stringify({ ...command, id }));
    return new Promise((resolve, reject) => this.waiting.set(id, { resolve, reject }));
  }

  close(): void {
    this.closed = true;
    clearTimeout(this.timer);
    this.ws?.close();
  }
}
