/**
 * WebGL2 waterfall.
 *
 * Rows live in a ring-buffer texture as the raw bytes from the server; a new row is one
 * one-line texture upload. Frequency placement, dB scaling and colors all happen in the
 * fragment shader, so zooming, retuning or changing the colormap costs nothing extra and
 * applies to the whole history.
 *
 * Each row keeps its own center, rate and size in a second texture. After a retune the old
 * rows therefore stay at their true frequencies instead of sliding along with the new band.
 */

import type { Row } from "./protocol";
import type { View } from "./view";

const HISTORY = 2048;
/** Rows held back so that uneven arrival doesn't make the scrolling uneven. */
const LAG = 1.5;

const VERTEX = `#version 300 es
void main() {
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

const FRAGMENT = `#version 300 es
precision highp float;
precision highp int;
uniform sampler2D u_rows;    // R8: power byte, one line per row
uniform sampler2D u_meta;    // RGBA32F: center offset (Hz), rate (Hz), nfft
uniform sampler2D u_colors;  // 256x1
uniform vec2 u_size;         // canvas size, device pixels
uniform float u_rowPx;       // height of a row, device pixels
uniform int u_top;           // texture line of the newest row that is fully on screen
uniform float u_frac;        // how far the next row has scrolled in, 0..1
uniform int u_valid;         // rows available from u_top backwards
uniform float u_center;      // view center relative to the meta offsets, Hz
uniform float u_span;        // view span, Hz
uniform vec2 u_wire;         // dB of byte 0 and byte 255
uniform vec2 u_range;        // dB shown as first and last color
out vec4 color;

void main() {
  float age = (u_size.y - gl_FragCoord.y) / u_rowPx;
  int back = int(floor(age - u_frac));  // -1 = the row still scrolling in
  color = vec4(0.035, 0.045, 0.05, 1.0);
  if (back >= u_valid) return;
  int line = (u_top - back + ${2 * HISTORY}) % ${HISTORY};
  vec4 meta = texelFetch(u_meta, ivec2(0, line), 0);

  float x = floor(gl_FragCoord.x);
  float f0 = u_center + (x / u_size.x - 0.5) * u_span;
  float hzPerBin = meta.y / meta.z;
  float p0 = (f0 - meta.x) / hzPerBin + 0.5 * meta.z + 0.5;
  float p1 = p0 + u_span / u_size.x / hzPerBin;
  int nfft = int(meta.z);
  int first = int(floor(p0));
  int last = max(first, int(ceil(p1)) - 1);
  if (last < 0 || first >= nfft) return;
  first = max(first, 0);
  last = min(last, nfft - 1);
  // Several bins share a pixel when zoomed out: show the strongest so carriers never vanish.
  int stride = (last - first) / 32 + 1;
  float v = 0.0;
  for (int i = 0; i < 33; i++) {
    int k = first + i * stride;
    if (k > last) break;
    v = max(v, texelFetch(u_rows, ivec2(k, line), 0).r);
  }
  float db = mix(u_wire.x, u_wire.y, v);
  float t = clamp((db - u_range.x) / (u_range.y - u_range.x), 0.0, 1.0);
  color = texelFetch(u_colors, ivec2(int(t * 255.0 + 0.5), 0), 0);
}`;

const UNIFORMS = [
  "u_rows", "u_meta", "u_colors", "u_size", "u_rowPx", "u_top", "u_frac", "u_valid",
  "u_center", "u_span", "u_wire", "u_range",
] as const; // prettier-ignore

function compile(gl: WebGL2RenderingContext, type: number, source: string): WebGLShader {
  const shader = gl.createShader(type)!;
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS) && !gl.isContextLost()) {
    throw new Error(`shader: ${gl.getShaderInfoLog(shader)}`);
  }
  return shader;
}

export class Waterfall {
  /** Rows received so far; the newest is number `head - 1`. */
  private head = 0;
  /** Rows scrolled onto the screen so far; trails `head` smoothly. */
  private pos = 0;
  private readonly gl: WebGL2RenderingContext;
  private readonly width: number;
  private locations!: Record<(typeof UNIFORMS)[number], WebGLUniformLocation | null>;
  private rowTexture!: WebGLTexture;
  private metaTexture!: WebGLTexture;
  private colorTexture!: WebGLTexture;
  private colors: Uint8Array = new Uint8Array(1024);
  private wire: [number, number] = [0, 1];
  // CPU copy: for the hover readout and to restore a lost context.
  private readonly bytes: Uint8Array;
  private readonly centers = new Float64Array(HISTORY);
  private readonly rates = new Float64Array(HISTORY);
  private readonly sizes = new Uint32Array(HISTORY);
  /** Offsets in the meta texture are relative to this, to stay precise as 32-bit floats. */
  private reference = 0;

  constructor(private readonly canvas: HTMLCanvasElement) {
    const gl = canvas.getContext("webgl2", {
      alpha: false,
      antialias: false,
      depth: false,
      powerPreference: "high-performance",
    });
    if (!gl) throw new Error("WebGL2 is not available");
    this.gl = gl;
    this.width = Math.min(16384, gl.getParameter(gl.MAX_TEXTURE_SIZE) as number);
    this.bytes = new Uint8Array(this.width * HISTORY);
    this.setup();
    canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());
    canvas.addEventListener("webglcontextrestored", () => this.setup());
  }

  private setup(): void {
    const gl = this.gl;
    const program = gl.createProgram();
    gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS) && !gl.isContextLost()) {
      throw new Error(`shader: ${gl.getProgramInfoLog(program)}`);
    }
    gl.useProgram(program);
    this.locations = Object.fromEntries(
      UNIFORMS.map((n) => [n, gl.getUniformLocation(program, n)]),
    ) as typeof this.locations;
    gl.bindVertexArray(gl.createVertexArray());
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);

    const texture = (unit: number): WebGLTexture => {
      const t = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, t);
      for (const p of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) {
        gl.texParameteri(gl.TEXTURE_2D, p, gl.NEAREST);
      }
      return t;
    };
    this.rowTexture = texture(0);
    gl.texStorage2D(gl.TEXTURE_2D, 1, gl.R8, this.width, HISTORY);
    if (this.head > 0) {
      gl.texSubImage2D(
        gl.TEXTURE_2D, 0, 0, 0, this.width, HISTORY, gl.RED, gl.UNSIGNED_BYTE, this.bytes,
      ); // prettier-ignore
    }
    this.metaTexture = texture(1);
    gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA32F, 1, HISTORY);
    this.colorTexture = texture(2);
    gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA8, 256, 1);
    gl.uniform1i(this.locations.u_rows, 0);
    gl.uniform1i(this.locations.u_meta, 1);
    gl.uniform1i(this.locations.u_colors, 2);
    this.setColors(this.colors);
    this.rebase(this.reference);
  }

  setColors(table: Uint8Array): void {
    const gl = this.gl;
    this.colors = table;
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D, this.colorTexture);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, 256, 1, gl.RGBA, gl.UNSIGNED_BYTE, table);
  }

  /** Recompute all center offsets around a new reference frequency (after a retune). */
  private rebase(reference: number): void {
    this.reference = reference;
    const meta = new Float32Array(HISTORY * 4);
    for (let i = 0; i < HISTORY; i++) meta.set(this.metaOf(i), i * 4);
    const gl = this.gl;
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, this.metaTexture);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, 1, HISTORY, gl.RGBA, gl.FLOAT, meta);
  }

  private metaOf(line: number): [number, number, number, number] {
    // Unused lines get a harmless non-zero size; they are never drawn.
    const center = this.centers[line]! - this.reference;
    return [center, this.rates[line] || 1, this.sizes[line] || 1, 0];
  }

  push(row: Row): void {
    const gl = this.gl;
    const line = this.head % HISTORY;
    let { bins, nfft } = row;
    if (nfft > this.width) {
      // FFT larger than this GPU's textures: merge neighbours, keeping the strongest.
      const factor = Math.ceil(nfft / this.width);
      nfft = Math.floor(nfft / factor);
      const merged = new Uint8Array(nfft);
      for (let i = 0; i < nfft * factor; i++) {
        const k = Math.floor(i / factor);
        if (bins[i]! > merged[k]!) merged[k] = bins[i]!;
      }
      bins = merged;
    }
    this.bytes.set(bins, line * this.width);
    this.centers[line] = row.center;
    this.rates[line] = row.rate;
    this.sizes[line] = nfft;
    this.wire = [row.dbMin, row.dbMax];

    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.rowTexture);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, line, nfft, 1, gl.RED, gl.UNSIGNED_BYTE, bins);
    if (row.center !== this.reference) {
      this.rebase(row.center);
    } else {
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, this.metaTexture);
      const meta = new Float32Array(this.metaOf(line));
      gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, line, 1, 1, gl.RGBA, gl.FLOAT, meta);
    }
    this.head++;
  }

  /** Move the scroll position on by `dt` seconds at about `rowsPerS`. */
  advance(dt: number, rowsPerS: number): void {
    const target = this.head - LAG;
    const behind = target - this.pos;
    if (behind > rowsPerS || behind > HISTORY / 4) {
      this.pos = target; // the tab was hidden or the connection stalled: jump to the present
    } else {
      this.pos += dt * rowsPerS * Math.max(0, 1 + 0.15 * behind);
    }
    this.pos = Math.max(0, Math.min(this.head, this.pos));
  }

  /** Draw at the canvas's current size. `rowPx` is in device pixels. */
  draw(view: View, range: [number, number], rowPx: number): void {
    const gl = this.gl;
    const u = this.locations;
    const { width, height } = this.canvas;
    const whole = Math.floor(this.pos);
    // One line of the ring is about to be overwritten, so never show more than HISTORY - 1.
    const valid = Math.max(0, Math.min(whole, HISTORY - 1 - (this.head - whole)));
    gl.viewport(0, 0, width, height);
    gl.uniform2f(u.u_size, width, height);
    gl.uniform1f(u.u_rowPx, rowPx);
    gl.uniform1i(u.u_top, (whole - 1 + HISTORY) % HISTORY);
    gl.uniform1f(u.u_frac, this.pos - whole);
    gl.uniform1i(u.u_valid, valid);
    gl.uniform1f(u.u_center, view.center - this.reference);
    gl.uniform1f(u.u_span, view.span);
    gl.uniform2f(u.u_wire, ...this.wire);
    gl.uniform2f(u.u_range, ...range);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  /** Level in dB of the row drawn `age` rows below the top, at frequency `freq`. */
  levelAt(age: number, freq: number): number | null {
    const whole = Math.floor(this.pos);
    const n = whole - 1 - Math.floor(age - (this.pos - whole));
    if (n < 0 || n >= this.head || this.head - n >= HISTORY) return null;
    const line = n % HISTORY;
    const size = this.sizes[line]!;
    const k = Math.round(((freq - this.centers[line]!) / this.rates[line]! + 0.5) * size);
    if (k < 0 || k >= size) return null;
    const [lo, hi] = this.wire;
    return lo + (this.bytes[line * this.width + k]! / 255) * (hi - lo);
  }
}
