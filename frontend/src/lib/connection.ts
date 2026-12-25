import {
  parseEchoRow,
  parsePictureLines,
  parseRow,
  type EchoRow,
  type PictureLines,
  type Reply,
  type Request,
  type Row,
  type ServerMessage,
} from "./protocol";
import type { FromWorker, LinkStatus, ToWorker } from "./socket.worker";

/** Acknowledge every few rows; the server allows 32 unacknowledged ones. */
const ACK_EVERY = 4;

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
  picture(lines: PictureLines): void;
  echoRow(row: EchoRow): void;
  message(message: Exclude<ServerMessage, Reply>): void;
  status(status: LinkStatus): void;
}

/** The page's side of the socket worker: requests, replies and rows. */
export class Connection {
  private readonly worker = new Worker(new URL("./socket.worker.ts", import.meta.url), {
    type: "module",
  });
  private status: LinkStatus = "connecting";
  private nextId = 1;
  private unacked = 0;
  private waiting = new Map<number, { resolve: () => void; reject: (e: Error) => void }>();

  constructor(
    url: string,
    private readonly on: Handlers,
  ) {
    this.worker.onmessage = ({ data }: MessageEvent<FromWorker>) => {
      if (data.type === "binary") this.receiveBinary(data.data);
      else if (data.type === "text") this.receiveJson(JSON.parse(data.text) as ServerMessage);
      else this.setStatus(data.status);
    };
    this.post({ type: "connect", url });
  }

  private post(message: ToWorker, transfer: Transferable[] = []): void {
    this.worker.postMessage(message, transfer);
  }

  private setStatus(status: LinkStatus): void {
    this.status = status;
    this.unacked = 0;
    if (status !== "open") {
      for (const { reject } of this.waiting.values()) {
        reject(new RequestError("disconnected", "The connection to radiokit was lost."));
      }
      this.waiting.clear();
    }
    this.on.status(status);
  }

  private receiveBinary(data: ArrayBuffer): void {
    const row = parseRow(data);
    if (!row) {
      const lines = parsePictureLines(data);
      if (lines) this.on.picture(lines);
      const echoes = lines ? null : parseEchoRow(data);
      if (echoes) this.on.echoRow(echoes);
      return;
    }
    this.on.row(row);
    // Sent from here, not from the worker: it tells the server that the page keeps up.
    if (++this.unacked >= ACK_EVERY) {
      this.unacked = 0;
      this.post({ type: "send", text: JSON.stringify({ cmd: "ack", seq: row.seq }) });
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
    if (this.status !== "open") {
      return Promise.reject(new RequestError("disconnected", "Not connected to radiokit."));
    }
    const id = this.nextId++;
    this.post({ type: "send", text: JSON.stringify({ ...command, id }) });
    return new Promise((resolve, reject) => this.waiting.set(id, { resolve, reject }));
  }

  /** Where received audio goes. */
  sendAudioTo(port: MessagePort | null): void {
    this.post({ type: "audio", port }, port ? [port] : []);
  }

  close(): void {
    this.post({ type: "close" });
  }
}
