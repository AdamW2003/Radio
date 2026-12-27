<script lang="ts">
  /** How long to make each leg of a dipole antenna for what the page receives. */
  import { dipoleLeg, formatLeg, LOWEST_DIPOLE_HZ } from "../lib/antenna";
  import { formatFreqInput } from "../lib/format";

  interface Props {
    /** Hz. Nothing is shown without it. */
    freq: number | null;
    /** What it is for, if the page receives different things. */
    of?: string;
    /** Also say the millimeters. */
    exact?: boolean;
  }
  let { freq, of, exact = false }: Props = $props();
</script>

{#if freq}
  <span class="leg" data-testid="dipole-leg">
    {#if freq < LOWEST_DIPOLE_HZ}
      Antenna: <b>a long wire</b>, not the dipole
    {:else}
      <span title="A quarter of the wavelength at {formatFreqInput(freq)} MHz, less 5% for real wires">
        Each dipole leg: <b>{formatLeg(dipoleLeg(freq), exact)}</b>{of ? ` for ${of}` : ""}
      </span>
    {/if}
  </span>
{/if}

<style>
  .leg {
    color: var(--muted);
    white-space: nowrap;
  }

  b {
    color: var(--text);
  }
</style>
