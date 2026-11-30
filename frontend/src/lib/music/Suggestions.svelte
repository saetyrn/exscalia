<!--
	The music fill-in pass's close calls in the review tray (routes/pending):
	what each song would become, and its candidate covers to pick from.
	Accepting writes it with an Undo (backend/app/music_fill.py); dismissing
	leaves the song alone until OMNIA is asked to look again.
-->
<script lang="ts">
	import type { MusicSuggestion } from './api';

	let {
		items,
		busy = false,
		onaccept,
		ondismiss
	}: {
		items: MusicSuggestion[];
		busy?: boolean;
		onaccept: (song: string, cover: string | null) => void;
		ondismiss: (song: string) => void;
	} = $props();

	const LABELS: Record<string, string> = {
		title: 'Title',
		artist: 'Artist',
		album: 'Album',
		year: 'Year',
		genre: 'Genre'
	};

	// The cover each song will take: its suggestion's choice until another is
	// picked; null is none.
	let picked: Record<string, string | null> = $state({});
	const chosen = (s: MusicSuggestion) => (s.song in picked ? picked[s.song] : s.chosen);
</script>

{#each items as s (s.song)}
	<section class="change music">
		<div class="row">
			<span class="badge">music</span>
			<span class="path">{s.title ?? 'Untitled'}{s.artist ? ` · ${s.artist}` : ''}</span>
		</div>
		{#if s.reason}
			<p class="rationale">{s.reason}</p>
		{/if}
		<div class="detail">
			{#if s.changes.length}
				<dl class="fields">
					{#each s.changes as c (c.field)}
						<dt>{LABELS[c.field] ?? c.field}</dt>
						<dd><span class="from">{c.from ?? '—'}</span> → <span class="to">{c.to}</span></dd>
					{/each}
				</dl>
			{/if}
			{#if s.covers.length}
				<div class="covers" role="radiogroup" aria-label="Cover for {s.title ?? 'this song'}">
					{#each s.covers as url, i (url)}
						<button
							type="button"
							role="radio"
							aria-checked={chosen(s) === url}
							class:on={chosen(s) === url}
							title="Cover {i + 1}"
							onclick={() => (picked[s.song] = url)}
						>
							<img src={url} alt="Cover {i + 1}" loading="lazy" referrerpolicy="no-referrer" />
						</button>
					{/each}
					<button
						type="button"
						role="radio"
						class="none"
						aria-checked={chosen(s) === null}
						class:on={chosen(s) === null}
						title="No cover"
						onclick={() => (picked[s.song] = null)}>None</button
					>
				</div>
			{/if}
			<div class="actions">
				<button class="primary" disabled={busy} onclick={() => onaccept(s.song, chosen(s))}>Accept</button>
				<button disabled={busy} onclick={() => ondismiss(s.song)}>Dismiss</button>
			</div>
		</div>
	</section>
{/each}

<style>
	.change {
		border: 1px solid var(--border);
		border-radius: var(--radius);
		margin-bottom: 10px;
		background: var(--bg-panel);
		overflow: hidden;
	}
	.row {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 12px 14px 4px;
	}
	.badge {
		font-size: 11px;
		text-transform: uppercase;
		letter-spacing: 0.06em;
		padding: 2px 7px;
		border-radius: 999px;
		border: 1px solid var(--border);
		color: var(--text-muted);
	}
	.path {
		font-weight: 600;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.rationale {
		margin: 2px 14px 0;
		color: var(--text-muted);
		font-size: 12.5px;
	}
	.detail {
		padding: 8px 14px 14px;
	}
	.fields {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 4px 14px;
		margin: 0 0 10px;
		font-size: 13px;
	}
	dt {
		color: var(--text-muted);
	}
	dd {
		margin: 0;
	}
	.from {
		color: var(--text-muted);
	}
	.to {
		font-weight: 600;
	}
	.covers {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin-bottom: 12px;
	}
	.covers button {
		width: 72px;
		height: 72px;
		padding: 0;
		border-radius: 8px;
		border: 2px solid var(--border);
		background: var(--bg-panel);
		overflow: hidden;
		cursor: pointer;
	}
	.covers button.on {
		border-color: var(--accent);
	}
	.covers button.none {
		font-size: 12px;
		color: var(--text-muted);
	}
	.covers img {
		width: 100%;
		height: 100%;
		object-fit: cover;
		display: block;
	}
	.actions {
		display: flex;
		gap: 8px;
	}
	@media (max-width: 760px) {
		.path {
			font-size: var(--m-row-text);
		}
		.fields {
			font-size: var(--m-meta);
		}
		.actions button {
			flex: 1;
		}
	}
</style>
