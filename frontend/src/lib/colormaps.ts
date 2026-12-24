/** Colormaps as evenly spaced sRGB anchors, interpolated to 256 entries for the shader. */
const ANCHORS = {
  turbo: [
    "#30123b", "#4040a2", "#466be3", "#4294ff", "#28bceb", "#18ddc2",
    "#32f298", "#6dfe62", "#a4fc3c", "#cdec34", "#eecf3a", "#fdac34",
    "#fb7e21", "#eb500e", "#d02f05", "#a91601", "#7a0403",
  ],
  viridis: [
    "#440154", "#48186a", "#472d7b", "#424086", "#3b528b", "#33638d",
    "#2c728e", "#26828e", "#21918c", "#1fa088", "#28ae80", "#3fbc73",
    "#5ec962", "#84d44b", "#addc30", "#d8e219", "#fde725",
  ],
  inferno: [
    "#000004", "#0b0724", "#210c4a", "#3d0965", "#57106e", "#71196e",
    "#8a226a", "#a32c61", "#bc3754", "#d24644", "#e45a31", "#f1731d",
    "#f98e09", "#fcac11", "#f9cb35", "#f2ea69", "#fcffa4",
  ],
  gray: [
    "#000000", "#101010", "#202020", "#303030", "#404040", "#505050",
    "#606060", "#707070", "#808080", "#909090", "#a0a0a0", "#b0b0b0",
    "#c0c0c0", "#d0d0d0", "#e0e0e0", "#f0f0f0", "#ffffff",
  ],
  classic: ["#000014", "#00205c", "#0050a0", "#1f9ac0", "#f2e85c", "#ff9020", "#e02010", "#6a0000"],
} satisfies Record<string, string[]>;

export type ColormapName = keyof typeof ANCHORS;

export const COLORMAPS: { name: ColormapName; label: string }[] = [
  { name: "classic", label: "Classic" },
  { name: "turbo", label: "Turbo" },
  { name: "viridis", label: "Viridis" },
  { name: "inferno", label: "Inferno" },
  { name: "gray", label: "Gray" },
];

/** 256 RGBA entries, weakest signal first. */
export function colormapTable(name: ColormapName): Uint8Array {
  const rgb = ANCHORS[name].map((h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)));
  const out = new Uint8Array(256 * 4);
  for (let i = 0; i < 256; i++) {
    const t = (i / 255) * (rgb.length - 1);
    const k = Math.min(Math.floor(t), rgb.length - 2);
    for (let c = 0; c < 3; c++) {
      const a = rgb[k]![c]!;
      const b = rgb[k + 1]![c]!;
      out[i * 4 + c] = Math.round(a + (b - a) * (t - k));
    }
    out[i * 4 + 3] = 255;
  }
  return out;
}
