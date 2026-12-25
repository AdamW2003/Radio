<script lang="ts">
  /** A weather image on the map. It is drawn by the graphics card, so moving the map stays smooth. */
  import type { MapFrame } from "./TrackMap.svelte";
  import { triangulate } from "../lib/overlay";
  import type { ImageMesh } from "../lib/protocol";

  interface Props {
    frame: MapFrame;
    url: string;
    mesh: ImageMesh;
    /** Pixels and lines by which the image is moved. */
    shift: { dx: number; dy: number };
    /** 0 to 1. */
    opacity: number;
  }
  let { frame, url, mesh, shift, opacity }: Props = $props();

  const VERTEX = `#version 300 es
    uniform vec2 middle, reach, size;
    in vec4 corner;
    out vec2 uv;
    void main() {
      uv = corner.zw / size;
      gl_Position = vec4((corner.xy - middle) / reach, 0.0, 1.0);
    }`;
  // Lost lines are black, which nothing else in an image is. The map shows through them.
  const FRAGMENT = `#version 300 es
    precision highp float;
    uniform sampler2D image;
    uniform float opacity;
    in vec2 uv;
    out vec4 color;
    void main() {
      vec3 c = texture(image, uv).rgb;
      if (uv != clamp(uv, 0.0, 1.0) || c.r + c.g + c.b == 0.0) discard;
      color = vec4(c * opacity, opacity);
    }`;

  let canvas: HTMLCanvasElement;
  let problem = $state<string | null>(null);
  let gl = $state.raw<WebGL2RenderingContext | null>(null);
  let program: WebGLProgram;
  /** The address of the image that the graphics card has. */
  let loaded = $state<string | null>(null);
  /** Goes up when the graphics card has forgotten everything. */
  let lost = $state(0);

  function setup() {
    const g = canvas.getContext("webgl2", { premultipliedAlpha: true, antialias: true });
    if (!g) {
      problem = "This browser can't draw images on the map (it has no WebGL2).";
      return;
    }
    program = g.createProgram();
    for (const [type, source] of [[g.VERTEX_SHADER, VERTEX], [g.FRAGMENT_SHADER, FRAGMENT]] as const) { // prettier-ignore
      const shader = g.createShader(type)!;
      g.shaderSource(shader, source);
      g.compileShader(shader);
      g.attachShader(program, shader);
    }
    g.linkProgram(program);
    g.useProgram(program);
    g.bindBuffer(g.ARRAY_BUFFER, g.createBuffer());
    g.bindBuffer(g.ELEMENT_ARRAY_BUFFER, g.createBuffer());
    const corner = g.getAttribLocation(program, "corner");
    g.enableVertexAttribArray(corner);
    g.vertexAttribPointer(corner, 4, g.FLOAT, false, 0, 0);
    g.bindTexture(g.TEXTURE_2D, g.createTexture());
    g.texParameteri(g.TEXTURE_2D, g.TEXTURE_MIN_FILTER, g.LINEAR_MIPMAP_LINEAR);
    g.texParameteri(g.TEXTURE_2D, g.TEXTURE_MAG_FILTER, g.LINEAR);
    g.texParameteri(g.TEXTURE_2D, g.TEXTURE_WRAP_S, g.CLAMP_TO_EDGE);
    g.texParameteri(g.TEXTURE_2D, g.TEXTURE_WRAP_T, g.CLAMP_TO_EDGE);
    gl = g;
  }

  $effect(() => {
    setup();
    const forget = (e: Event) => {
      e.preventDefault();
      gl = loaded = null;
    };
    const restore = () => {
      lost++;
      setup();
    };
    canvas.addEventListener("webglcontextlost", forget);
    canvas.addEventListener("webglcontextrestored", restore);
    return () => {
      canvas.removeEventListener("webglcontextlost", forget);
      canvas.removeEventListener("webglcontextrestored", restore);
      gl?.getExtension("WEBGL_lose_context")?.loseContext(); // (or the memory stays in use for a while)
    };
  });

  $effect(() => {
    const g = gl;
    const wanted = url;
    if (!g) return;
    const image = new Image();
    let current = true;
    image.onload = () => {
      if (!current) return;
      const most = g.getParameter(g.MAX_TEXTURE_SIZE) as number;
      let source: TexImageSource = image;
      if (image.naturalHeight > most) {
        const smaller = new OffscreenCanvas(image.naturalWidth, most);
        smaller.getContext("2d")!.drawImage(image, 0, 0, smaller.width, most);
        source = smaller;
      }
      g.texImage2D(g.TEXTURE_2D, 0, g.RGB, g.RGB, g.UNSIGNED_BYTE, source);
      g.generateMipmap(g.TEXTURE_2D);
      problem = null;
      loaded = wanted;
    };
    image.onerror = () => {
      if (current) problem = "The image could not be loaded.";
    };
    image.src = wanted;
    return () => (current = false);
  });

  const triangles = $derived(triangulate(mesh, frame.origin, shift));

  $effect(() => {
    if (!gl) return;
    gl.bufferData(gl.ARRAY_BUFFER, triangles.corners, gl.STATIC_DRAW);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, triangles.indices, gl.STATIC_DRAW);
  });

  $effect(() => {
    const { view, size } = frame;
    const ratio = window.devicePixelRatio || 1;
    const [width, height] = [Math.round(size.width * ratio), Math.round(size.height * ratio)];
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    if (!gl || !loaded) return;
    const place = (name: string) => gl!.getUniformLocation(program, name);
    gl.viewport(0, 0, width, height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.uniform2f(place("middle"), view.x, view.y);
    gl.uniform2f(place("reach"), size.width / 2 / view.scale, size.height / 2 / view.scale);
    gl.uniform2f(place("size"), mesh.x.at(-1)!, mesh.y.at(-1)!);
    gl.uniform1f(place("opacity"), opacity);
    gl.drawElements(gl.TRIANGLES, triangles.indices.length, gl.UNSIGNED_INT, 0);
  });
</script>

<canvas bind:this={canvas} data-testid="image-layer" data-loaded={loaded} data-lost={lost}></canvas>
{#if problem}<p role="alert">{problem}</p>{/if}

<style>
  canvas {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    pointer-events: none;
  }

  p {
    position: absolute;
    bottom: 40px;
    left: 12px;
    margin: 0;
    padding: 6px 10px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 4px;
    color: var(--bad);
  }
</style>
