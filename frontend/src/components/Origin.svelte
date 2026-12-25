<script lang="ts">
  /** Says where a value comes from, so that what was received is never mixed up with the rest. */
  const TITLES = {
    received: "Measured in the signal",
    inferred: "Concluded from what was received. It can be wrong.",
    calculated: "Worked out from positions and tables, not from what was received",
  };
  let { of }: { of: keyof typeof TITLES } = $props();
</script>

<span class={["origin", of]} title={TITLES[of]}>{of[0]!.toUpperCase() + of.slice(1)}</span>

<style>
  .origin {
    display: inline-block;
    padding: 0 6px;
    border: 1px solid var(--trace);
    border-radius: 3px;
    color: var(--muted);
    font-size: 11px;
    font-weight: normal;
    white-space: nowrap;
  }

  .inferred {
    border-style: dashed;
  }

  .calculated {
    border: 3px double var(--muted);
  }
</style>
