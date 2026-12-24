/**
 * Owns the WebSocket, away from the page.
 *
 * Audio goes from here directly to the audio thread. Drawing, layout or a slow click handler
 * on the page can therefore delay the picture, but never the sound.
 */

import { parseAudio } from "./protocol";

export type LinkStatus = "connecting" | "open" | "lost";

export type ToWorker =
  | { type: "connect"; url: string }
  | { type: "send"; text: string }
  | { type: "audio"; port: MessagePort | null }
  | { type: "close" };

export type FromWorker =
  | { type: "status"; status: LinkStatus }
  | { type: "text"; text: string }
  | { type: "binary"; data: ArrayBuffer };

const RETRY_MS = [250, 500, 1000, 2000, 4000];

let ws: WebSocket | null = null;
let audio: MessagePort | null = null;
let attempts = 0;
let timer: ReturnType<typeof setTimeout> | undefined;

const post = (message: FromWorker, transfer: Transferable[] = []) =>
  self.postMessage(message, { transfer });

function connect(url: string): void {
  const socket = new WebSocket(url);
  ws = socket;
  socket.binaryType = "arraybuffer";
  socket.onopen = () => {
    attempts = 0;
    post({ type: "status", status: "open" });
  };
  socket.onmessage = ({ data }: MessageEvent<string | ArrayBuffer>) => {
    if (typeof data === "string") {
      post({ type: "text", text: data });
      return;
    }
    const chunk = parseAudio(data);
    if (chunk) audio?.postMessage(chunk, [data]);
    else post({ type: "binary", data }, [data]);
  };
  socket.onclose = () => {
    post({ type: "status", status: "lost" });
    const delay = RETRY_MS[Math.min(attempts++, RETRY_MS.length - 1)]!;
    timer = setTimeout(() => connect(url), delay);
  };
}

self.onmessage = ({ data: m }: MessageEvent<ToWorker>) => {
  if (m.type === "connect") connect(m.url);
  else if (m.type === "send" && ws?.readyState === WebSocket.OPEN) ws.send(m.text);
  else if (m.type === "audio") audio = m.port;
  else if (m.type === "close") {
    clearTimeout(timer);
    if (ws) ws.onclose = null;
    ws?.close();
    self.close();
  }
};
