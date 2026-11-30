import { describe, expect, it } from 'vitest';
import { objectFamily, objectKey, type StageObject } from './objects';

describe('objectFamily', () => {
	it('puts objects drawn by the same programs together', () => {
		expect(objectFamily({ kind: 'cd', cover: '/a.jpg' })).toBe(objectFamily({ kind: 'cd', cover: '/b.jpg' }));
		expect(objectFamily({ kind: 'blank' })).toBe(objectFamily({ kind: 'cd', cover: null }));
		expect(objectFamily({ kind: 'folder', colour: 'ff0000', glyph: 'note', pinned: false })).toBe(
			objectFamily({ kind: 'folder', colour: '00ff00', glyph: 'star', pinned: false })
		);
	});

	it('keeps apart what a shader tells apart', () => {
		const all: StageObject[] = [
			{ kind: 'cd', cover: null },
			{ kind: 'cd', cover: '/a.jpg' },
			{ kind: 'vinyl', cover: '/a.jpg' },
			{ kind: 'case', cover: '/a.jpg' },
			{ kind: 'sleeve', cover: '/a.jpg' },
			{ kind: 'folder', colour: 'ff0000', glyph: null, pinned: false },
			{ kind: 'folder', colour: 'ff0000', glyph: 'note', pinned: false },
			{ kind: 'folder', colour: 'ff0000', glyph: 'note', pinned: true },
			{ kind: 'glass', shape: 'heart' },
			{ kind: 'glass', shape: 'stack' },
			{ kind: 'glass', shape: 'clock' }
		];
		expect(new Set(all.map(objectFamily)).size).toBe(all.length);
	});

	it('is the same for the same object', () => {
		const a: StageObject = { kind: 'vinyl', cover: '/a.jpg' };
		const b: StageObject = { kind: 'vinyl', cover: '/a.jpg' };
		expect(objectKey(a)).toBe(objectKey(b));
		expect(objectFamily(a)).toBe(objectFamily(b));
	});
});
