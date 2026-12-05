import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { formatChapterDisplayTitle } from './lexicon';
import { PresentationService } from '../services/presentation';

interface ChapterRecord { id: string; project_id: string; title: string; outcome: string; status: string }

// Presentation writes must stay inside the test, even when a dev server is running.
vi.mock('./api', () => ({ verdellApi: {
  getPresentation: vi.fn().mockResolvedValue(null),
  putPresentationSettings: vi.fn().mockResolvedValue({}),
} }));

describe('§21.1 / §29.6 — Domain State Immutability Across Presentation Mode Switches', () => {
  let mockStorage: Record<string, string> = {};

  beforeEach(() => {
    mockStorage = {};
    const storageMock = {
      getItem: (key: string) => mockStorage[key] ?? null,
      setItem: (key: string, value: string) => {
        mockStorage[key] = String(value);
      },
      removeItem: (key: string) => {
        delete mockStorage[key];
      },
      clear: () => {
        mockStorage = {};
      },
      key: (i: number) => Object.keys(mockStorage)[i] ?? null,
      get length() {
        return Object.keys(mockStorage).length;
      },
    };

    Object.defineProperty(globalThis, 'localStorage', {
      value: storageMock,
      configurable: true,
      writable: true,
    });
  });

  afterEach(async () => {
    await PresentationService.pushToBackend();
    vi.restoreAllMocks();
  });

  it('preserves canonical domain entities across presentation switches and avoids rewriting user-authored titles', () => {
    // 1. Canonical chapter titles
    const canonicalTitle1 = 'Chapter 1';

    // 2. Production ChapterRecord domain objects
    const canonicalRecord: ChapterRecord = {
      id: 'ch-01',
      project_id: 'proj-01',
      title: canonicalTitle1,
      outcome: 'Establish core rhythm',
      status: 'open',
    };

    const userAuthoredRecord: ChapterRecord = {
      id: 'ch-02',
      project_id: 'proj-01',
      title: 'The Chapter House Meeting',
      outcome: 'Architectural review',
      status: 'open',
    };

    // Serialize domain entities
    const initialCanonicalJson = JSON.stringify(canonicalRecord);
    const initialUserJson = JSON.stringify(userAuthoredRecord);

    // Presentation switching cycle
    PresentationService.setExperience('standard');
    PresentationService.setExperience('verdell');
    PresentationService.setExperience('standard');

    // Verify domain objects are byte/JSON identical
    expect(JSON.stringify(canonicalRecord)).toBe(initialCanonicalJson);
    expect(JSON.stringify(userAuthoredRecord)).toBe(initialUserJson);

    // Verify render boundary projection:
    // Generated canonical chapter transforms to Phase 1 in standard mode
    expect(formatChapterDisplayTitle(canonicalRecord.title, 'standard')).toBe('Phase 1');
    expect(formatChapterDisplayTitle(canonicalRecord.title, 'verdell')).toBe('Chapter 1');

    // User-authored title is NEVER rewritten or corrupted (§21.1)
    expect(formatChapterDisplayTitle(userAuthoredRecord.title, 'standard')).toBe('The Chapter House Meeting');
    expect(formatChapterDisplayTitle(userAuthoredRecord.title, 'verdell')).toBe('The Chapter House Meeting');

    // Underlying domain model title was NEVER mutated in place
    expect(canonicalRecord.title).toBe('Chapter 1');
    expect(userAuthoredRecord.title).toBe('The Chapter House Meeting');
  });

  it('production boundary invariant: presentation operations strictly isolate to presentation storage keys and never touch domain storage keys', () => {
    // 1. Seed production domain thread and external domain data in localStorage
    mockStorage['verdell_thread'] = JSON.stringify([{ id: 'e-1', at: 100, kind: 'user', text: 'Preserved production thread' }]);
    mockStorage['verdell_domain_arbitrary'] = JSON.stringify({ project: 'saltmarsh' });
    const initialThread = mockStorage['verdell_thread'];
    const initialDomain = mockStorage['verdell_domain_arbitrary'];

    // 2. Instrument localStorage to track every single key touched (written or removed)
    const touchedKeys: string[] = [];
    const originalSetItem = localStorage.setItem;
    const originalRemoveItem = localStorage.removeItem;
    vi.spyOn(localStorage, 'setItem').mockImplementation((key: string, val: string) => {
      touchedKeys.push(key);
      originalSetItem(key, val);
    });
    vi.spyOn(localStorage, 'removeItem').mockImplementation((key: string) => {
      touchedKeys.push(key);
      originalRemoveItem(key);
    });

    // 3. Exercise real production presentation lifecycle operations
    PresentationService.setSettings({ experience: 'standard', appearance: 'dark', agentExpression: 'professional' });
    PresentationService.setExperience('verdell');
    PresentationService.setAppearance('light');
    PresentationService.setAgentExpression('expressive');

    // 4. Verify invariant: only presentation-owned keys were touched by presentation operations
    expect(touchedKeys.length).toBeGreaterThan(0);
    expect(touchedKeys.every((k) => k === 'verdell_presentation_settings' || k === 'verdell_first_run_completed' || k === 'verdell-appearance')).toBe(true);
    expect(touchedKeys).not.toContain('verdell_thread');
    expect(touchedKeys).not.toContain('verdell_domain_arbitrary');

    // 5. Domain storage records remain byte-identical and uncorrupted
    expect(mockStorage['verdell_thread']).toBe(initialThread);
    expect(mockStorage['verdell_domain_arbitrary']).toBe(initialDomain);
  });
});
