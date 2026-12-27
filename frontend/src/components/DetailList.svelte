<script lang="ts">
  /** Names and values in two columns, with where a value comes from in its tooltip. */
  import type { Detail } from "../lib/details";

  let { details, rows = false }: { details: Detail[]; rows?: boolean } = $props();
</script>

<dl>
  {#each details as [name, value, how] (name)}
    <div class={{ wide: rows || value.length > 25 }}>
      <dt>{name}</dt>
      <dd title={how ? `${value}. ${how}.` : value}>{value}</dd>
    </div>
  {/each}
</dl>

<style>
  dl {
    display: grid;
    grid-template-columns: 1fr 1fr;
    grid-auto-flow: dense;
    gap: 2px 14px;
    margin: 0;
    font-size: 12px;
  }

  .wide {
    grid-column: 1 / -1;
  }

  dl div {
    display: flex;
    gap: 8px;
    min-width: 0;
  }

  dt {
    flex: none;
    width: 74px;
    color: var(--muted);
  }

  dd {
    margin: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .wide dd {
    white-space: normal;
  }
</style>
