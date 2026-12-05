/**
 * PresentationService
 * §21 & §30 Stage 5 Presentation Architecture owner.
 *
 * Manages the three independent presentation axes:
 * 1. Experience: 'verdell' | 'standard' (default: 'verdell')
 * 2. Appearance: 'system' | 'light' | 'dark' (default: 'system')
 * 3. Agent Expression: 'follow' | 'expressive' | 'professional' (default: 'follow')
 *
 * Implements theme resolution, no-flash DOM updating, state preservation,
 * and the UI lexicon translation seam.
 */

import React, { createContext, useContext, useEffect, useState, useMemo } from 'react';
import { translate, ExperienceMode } from '../lib/lexicon';
export type { ExperienceMode } from '../lib/lexicon';

export type AppearanceMode = 'system' | 'light' | 'dark';
export type AgentExpressionMode = 'follow' | 'expressive' | 'professional';

export type ResolvedAppearance = 'light' | 'dark';
export type ThemeTokenSet = 'warm' | 'warm-dark' | 'light-neutral' | 'dark-neutral';
export type ResolvedExpression = 'expressive' | 'professional';

export interface PresentationSettings {
  experience: ExperienceMode;
  appearance: AppearanceMode;
  agentExpression: AgentExpressionMode;
}

export interface PresentationProfile {
  settings: PresentationSettings;
  experience: ExperienceMode;
  appearance: AppearanceMode;
  agentExpression: AgentExpressionMode;
  resolvedAppearance: ResolvedAppearance;
  resolvedTheme: ThemeTokenSet;
  resolvedExpression: ResolvedExpression;
  effectiveAgentExpression: ResolvedExpression;
  isVerdell: boolean;
  isStandard: boolean;
  t: (key: string, fallback?: string) => string;
}

const SETTINGS_STORAGE_KEY = 'verdell_presentation_settings';
const FIRST_RUN_STORAGE_KEY = 'verdell_first_run_completed';

export const DEFAULT_PRESENTATION_SETTINGS: PresentationSettings = {
  experience: 'verdell',
  appearance: 'system',
  agentExpression: 'follow',
};

export const PROFESSIONAL_EXPRESSION_DIRECTIVE =
  'Communicate plainly and professionally. Do not adopt a distinctive persona voice. Your judgement, standards, and willingness to disagree are unchanged.';

class PresentationManager {
  private settings: PresentationSettings;
  private listeners: Set<(profile: PresentationProfile) => void> = new Set();
  private mql: MediaQueryList | null = null;
  private localWriteGeneration: number = 0;
  private isPushing = false;
  private pendingPushPayload: {
    experience: ExperienceMode;
    appearance: AppearanceMode;
    expression: AgentExpressionMode;
  } | null = null;
  private pushPromise: Promise<void> = Promise.resolve();

  constructor() {
    this.settings = this.loadSettings();
    this.settings.appearance = this.localAppearance() ?? this.settings.appearance;
    if (typeof window !== 'undefined' && window.matchMedia) {
      this.mql = window.matchMedia('(prefers-color-scheme: dark)');
      this.mql.addEventListener?.('change', () => {
        if (this.settings.appearance === 'system') {
          this.notify();
        }
      });
    }
  }

  private localAppearance(): AppearanceMode | null {
    try {
      const value = localStorage.getItem('verdell-appearance');
      return value === 'light' || value === 'dark' || value === 'system' ? value : null;
    } catch { return null; }
  }

  private loadSettings(): PresentationSettings {
    if (typeof window === 'undefined') return { ...DEFAULT_PRESENTATION_SETTINGS };
    try {
      const raw = localStorage.getItem(SETTINGS_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        return {
          experience: parsed.experience === 'standard' ? 'standard' : 'verdell',
          appearance:
            parsed.appearance === 'light' || parsed.appearance === 'dark' || parsed.appearance === 'system'
              ? parsed.appearance
              : 'system',
          agentExpression:
            parsed.agentExpression === 'expressive' || parsed.agentExpression === 'professional' || parsed.agentExpression === 'follow'
              ? parsed.agentExpression
              : 'follow',
        };
      }
    } catch {
      // ignore
    }
    return { ...DEFAULT_PRESENTATION_SETTINGS };
  }

  private persistSettings(): void {
    if (typeof window === 'undefined') return;
    try {
      localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(this.settings));
    } catch {
      // ignore
    }
  }

  public getSettings(): PresentationSettings {
    return { ...this.settings };
  }

  public resolveAppearance(appearance: AppearanceMode, isSystemDark: boolean): ResolvedAppearance {
    if (appearance === 'dark') return 'dark';
    if (appearance === 'light') return 'light';
    return isSystemDark ? 'dark' : 'light';
  }

  public resolveTheme(
    experience: ExperienceMode,
    appearance: AppearanceMode,
    isSystemDark: boolean
  ): ThemeTokenSet {
    const resolvedApp = this.resolveAppearance(appearance, isSystemDark);
    if (experience === 'verdell') {
      return resolvedApp === 'dark' ? 'warm-dark' : 'warm';
    }
    return resolvedApp === 'dark' ? 'dark-neutral' : 'light-neutral';
  }

  public resolveExpression(
    expression: AgentExpressionMode,
    experience: ExperienceMode
  ): ResolvedExpression {
    if (expression === 'expressive') return 'expressive';
    if (expression === 'professional') return 'professional';
    return experience === 'verdell' ? 'expressive' : 'professional';
  }

  public isSystemDark(): boolean {
    if (typeof window === 'undefined' || !window.matchMedia) return false;
    return window.matchMedia('(prefers-color-scheme: dark)').matches;
  }

  public calculateProfile(settings: PresentationSettings): PresentationProfile {
    const sysDark = this.isSystemDark();
    const resolvedAppearance = this.resolveAppearance(settings.appearance, sysDark);
    const resolvedTheme = this.resolveTheme(settings.experience, settings.appearance, sysDark);
    const resolvedExpression = this.resolveExpression(settings.agentExpression, settings.experience);
    const experience = settings.experience;

    return {
      settings: { ...settings },
      experience,
      appearance: settings.appearance,
      agentExpression: settings.agentExpression,
      resolvedAppearance,
      resolvedTheme,
      resolvedExpression,
      effectiveAgentExpression: resolvedExpression,
      isVerdell: experience === 'verdell',
      isStandard: experience === 'standard',
      t: (key: string, fallback?: string) => translate(key, experience, fallback),
    };
  }

  public getProfile(): PresentationProfile {
    return this.calculateProfile(this.settings);
  }

  public getInitialProfile(): PresentationProfile {
    return this.calculateProfile(DEFAULT_PRESENTATION_SETTINGS);
  }

  public setExperience(experience: ExperienceMode): void {
    this.setSettings({ experience });
  }

  public setAppearance(appearance: AppearanceMode): void {
    this.setSettings({ appearance });
  }

  public setAgentExpression(agentExpression: AgentExpressionMode): void {
    this.setSettings({ agentExpression });
  }

  public setSettings(partial: Partial<PresentationSettings>): void {
    this.localWriteGeneration++;
    // Appearance belongs to this device, including choices made through existing settings.
    if (partial.appearance) {
      try { localStorage.setItem('verdell-appearance', partial.appearance); } catch { /* Private window. */ }
    }
    this.settings = {
      ...this.settings,
      ...partial,
    };
    this.persistSettings();
    this.applyThemeToDom();
    this.notify();
    void this.pushToBackend();
  }

  public async syncWithBackend(): Promise<void> {
    const startingGeneration = this.localWriteGeneration;
    try {
      const { verdellApi } = await import('../lib/api');
      const data = await verdellApi.getPresentation();
      if (this.localWriteGeneration !== startingGeneration) {
        return;
      }
      if (data && data.experience) {
        this.settings = {
          ...this.settings,
          experience: data.experience as ExperienceMode,
          appearance: this.localAppearance() ?? data.appearance as AppearanceMode,
          agentExpression: data.expression as AgentExpressionMode,
        };
        this.persistSettings();
        this.applyThemeToDom();
        this.notify();
      }
    } catch {
      // Backend not running or offline; fallback to cached client settings
    }
  }

  public pushToBackend(): Promise<void> {
    this.pendingPushPayload = {
      experience: this.settings.experience,
      appearance: this.settings.appearance,
      expression: this.settings.agentExpression,
    };

    if (!this.isPushing) {
      this.isPushing = true;
      this.pushPromise = (async () => {
        try {
          while (this.pendingPushPayload !== null) {
            const payload = this.pendingPushPayload;
            this.pendingPushPayload = null;
            try {
              const { verdellApi } = await import('../lib/api');
              await verdellApi.putPresentationSettings(payload);
            } catch {
              // Backend unavailable; local persistence guarantees resilience
            }
          }
        } finally {
          this.isPushing = false;
        }
      })();
    }

    return this.pushPromise;
  }

  public applyThemeToDom(profile?: PresentationProfile): void {
    if (typeof document === 'undefined') return;
    const prof = profile || this.getProfile();
    const root = document.documentElement;
    root.setAttribute('data-theme', prof.resolvedTheme);
    root.setAttribute('data-experience', prof.experience);
    root.setAttribute('data-appearance', prof.resolvedAppearance);
    document.getElementById('verdell-favicon')?.setAttribute('href', `/brand/verdell-symbol-${prof.resolvedAppearance}.svg`);
    if (prof.resolvedAppearance === 'dark') {
      root.classList.add('dark');
    } else {
      root.classList.remove('dark');
    }
  }

  public isFirstRunCompleted(): boolean {
    if (typeof window === 'undefined') return true;
    try {
      return localStorage.getItem(FIRST_RUN_STORAGE_KEY) === 'true';
    } catch {
      return true;
    }
  }

  public setFirstRunCompleted(completed: boolean): void {
    if (typeof window === 'undefined') return;
    try {
      localStorage.setItem(FIRST_RUN_STORAGE_KEY, completed ? 'true' : 'false');
    } catch {
      // ignore
    }
  }

  public t(key: string, fallback?: string): string {
    return translate(key, this.settings.experience, fallback);
  }

  public subscribe(listener: (profile: PresentationProfile) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private notify(): void {
    const profile = this.getProfile();
    for (const listener of this.listeners) {
      try {
        listener(profile);
      } catch (err) {
        console.error('Error notifying presentation listener', err);
      }
    }
  }
}

export const PresentationService = new PresentationManager();

export interface PresentationContextValue extends PresentationProfile {
  setExperience: (exp: ExperienceMode) => void;
  setAppearance: (app: AppearanceMode) => void;
  setAgentExpression: (expr: AgentExpressionMode) => void;
  setSettings: (settings: Partial<PresentationSettings>) => void;
}

export const PresentationContext = createContext<PresentationContextValue>({
  ...PresentationService.getProfile(),
  setExperience: () => undefined,
  setAppearance: () => undefined,
  setAgentExpression: () => undefined,
  setSettings: () => undefined,
});

export const PresentationProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [profile, setProfile] = useState<PresentationProfile>(() => PresentationService.getProfile());

  useEffect(() => {
    PresentationService.applyThemeToDom(profile);
    void PresentationService.syncWithBackend();
    const unsubscribe = PresentationService.subscribe((next) => {
      setProfile(next);
      PresentationService.applyThemeToDom(next);
    });
    return unsubscribe;
  }, []);

  const value = useMemo<PresentationContextValue>(() => ({
    ...profile,
    setExperience: (exp) => PresentationService.setExperience(exp),
    setAppearance: (app) => PresentationService.setAppearance(app),
    setAgentExpression: (expr) => PresentationService.setAgentExpression(expr),
    setSettings: (settings) => PresentationService.setSettings(settings),
  }), [profile]);

  return React.createElement(PresentationContext.Provider, { value }, children);
};

export function usePresentation(): PresentationContextValue {
  return useContext(PresentationContext);
}
