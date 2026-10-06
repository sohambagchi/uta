<script lang="ts">
  // Rail: filled rounded square in the line colour. Bus and flex: outlined numeral box in ink.
  // With a route id it becomes a link to that route; inside a clickable row the click stops there.
  import { lineColor } from "../format";
  import { routeHref } from "../router.svelte";
  let { short, color = null, mode = "bus", size = 22, routeId = null, dir = 0, date = null }:
    { short: string | null; color?: string | null; mode?: string | null; size?: number;
      routeId?: string | null; dir?: number | null; date?: string | null } = $props();
  const rail = $derived(mode !== "bus");
  const fs = $derived((short ?? "").length <= 3 ? size * 0.5 : size * 0.43);
  const href = $derived(routeId ? routeHref(routeId, dir, date) : null);
</script>

{#snippet bullet()}
  <span class="rb" class:rail style:--s="{size}px" style:--fs="{fs}px" style:--lc={rail ? lineColor(short, color) : undefined} style:--li={rail ? `var(--line-ink-${short}, #fff)` : undefined}>{short ?? "?"}</span>
{/snippet}

{#if href}
  <a class="rl" {href} title="Route {short ?? ''}" onclick={(e) => e.stopPropagation()}>{@render bullet()}</a>
{:else}
  {@render bullet()}
{/if}

<style>
  .rb { display: inline-flex; align-items: center; justify-content: center; min-width: calc(var(--s) + 6px); height: var(--s); padding: 0 4px;
    border-radius: 3px; border: 1.5px solid var(--ink); color: var(--ink); font-size: var(--fs); font-weight: 700; font-stretch: 85%;
    flex: none; line-height: 1; }
  .rail { min-width: var(--s); padding: 0 3px; border-radius: calc(var(--s) * .23); border: 0; background: var(--lc); color: var(--li, #fff); }
  .rl { display: inline-flex; text-decoration: none; border-radius: 3px; }
  .rl:hover { outline: 2px solid var(--ink-2); outline-offset: 1px; }
</style>
