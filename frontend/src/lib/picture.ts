import type { PictureLines } from "./protocol";

/** Pixels of the picture being received, put together from lines as they arrive. */
export class PictureBuffer {
  readonly rgba: Uint8ClampedArray<ArrayBuffer>;
  private readonly received: Uint8Array;

  constructor(
    readonly id: number,
    readonly width: number,
    readonly height: number,
  ) {
    this.rgba = new Uint8ClampedArray(4 * width * height);
    this.received = new Uint8Array(height);
  }

  /** Add lines; returns false if they belong to another picture. */
  add({ picture, width, first, count, rgb }: PictureLines): boolean {
    if (picture !== this.id || width !== this.width || first + count > this.height) return false;
    let to = 4 * width * first;
    for (let from = 0; from < rgb.length; from += 3) {
      this.rgba[to++] = rgb[from]!;
      this.rgba[to++] = rgb[from + 1]!;
      this.rgba[to++] = rgb[from + 2]!;
      this.rgba[to++] = 255;
    }
    this.received.fill(1, first, first + count);
    return true;
  }

  /** Fill in the first `lines` lines from a copy, except where newer ones have arrived. */
  fill(rgba: Uint8ClampedArray, lines: number): void {
    const stride = 4 * this.width;
    for (let y = 0; y < Math.min(lines, this.height); y++) {
      if (this.received[y]) continue;
      this.rgba.set(rgba.subarray(y * stride, (y + 1) * stride), y * stride);
      this.received[y] = 1;
    }
  }
}
