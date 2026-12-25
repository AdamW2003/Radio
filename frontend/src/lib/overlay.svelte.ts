/** Which weather image lies on the map, and how. */

import { imageUrl } from "./meteor";
import type { CoastMatch, ImageMesh, MeteorPass } from "./protocol";
import { getJson } from "./radio.svelte";

class Overlay {
  pass = $state.raw<MeteorPass | null>(null);
  file = $state("");
  visible = $state(true);
  /** 0 to 1. */
  opacity = $state(0.8);
  /** Move the image to where its coastlines fit. */
  fitted = $state(false);
  mesh = $state.raw<ImageMesh | null>(null);
  /** Why the image can't be placed. */
  problem = $state<string | null>(null);
  /** undefined: not known yet. null: it can't be told. */
  match = $state.raw<CoastMatch | null | undefined>(undefined);

  readonly url = $derived(this.pass && imageUrl(this.pass.id, this.file));

  /** Put an image on the map. */
  async show(pass: MeteorPass, file: string): Promise<void> {
    const samePass = this.pass?.id === pass.id;
    this.pass = pass;
    this.file = file;
    this.visible = true;
    this.problem = null;
    this.match = undefined;
    if (!samePass) {
      this.mesh = null;
      this.fitted = false;
    }
    const url = imageUrl(pass.id, file);
    const current = () => this.url === url;
    try {
      const mesh = await getJson<ImageMesh>(`${url}/map`);
      if (!current()) return;
      this.mesh = mesh;
      const { match } = await getJson<{ match: CoastMatch | null }>(`${url}/coast`);
      if (current()) this.match = match;
    } catch (e) {
      if (!current()) return;
      const reason = e instanceof Error ? e.message : "";
      if (this.mesh) this.match = null;
      else this.problem = reason || "It can't be placed on the map.";
    }
  }

  clear(): void {
    this.pass = this.mesh = null;
    this.match = undefined;
  }
}

export const overlay = new Overlay();
