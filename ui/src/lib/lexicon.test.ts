import { describe, it, expect } from 'vitest';
import ts from 'typescript';
import fs from 'fs';
import path from 'path';
import { translate, UI_LEXICON } from './lexicon';

export const FORBIDDEN_NOUNS = [
  'Council',
  'Past Life',
  'Psyche',
  'Reincarnate',
  'Canon',
  'Prime',
  'Chapter',
];

export interface AstViolation {
  file: string;
  line: number;
  noun: string;
  text: string;
}

export function checkAstForForbiddenNouns(filePath: string, customCode?: string): AstViolation[] {
  const code = customCode !== undefined ? customCode : fs.readFileSync(filePath, 'utf8');
  const sf = ts.createSourceFile(filePath, code, ts.ScriptTarget.Latest, true);
  const violations: AstViolation[] = [];

  function checkText(text: string, node: ts.Node) {
    for (const noun of FORBIDDEN_NOUNS) {
      const regex = new RegExp(`\\b${noun}\\b`);
      if (regex.test(text)) {
        violations.push({
          file: filePath,
          line: sf.getLineAndCharacterOfPosition(node.getStart()).line + 1,
          noun,
          text: text.trim(),
        });
      }
    }
  }

  function visit(node: ts.Node) {
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
      checkText(node.text, node);
    } else if (ts.isJsxText(node)) {
      checkText(node.getText(), node);
    } else if (ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)) {
      checkText(node.text, node);
    }
    ts.forEachChild(node, visit);
  }

  visit(sf);
  return violations;
}

export function scanSourceDirectory(dir: string): string[] {
  let files: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      files = files.concat(scanSourceDirectory(full));
    } else if (
      entry.isFile() &&
      (entry.name.endsWith('.tsx') || entry.name.endsWith('.ts')) &&
      !entry.name.includes('.test.') &&
      !entry.name.includes('lexicon.ts')
    ) {
      files.push(full);
    }
  }
  return files;
}

describe('§21.7 / §29.6 — UI Lexicon and AST Noun Lint Rule', () => {
  it('AST lint rule: no source file in src/**/*.{ts,tsx} contains forbidden nouns outside lexicon module', () => {
    const srcDir = path.resolve(__dirname, '..');
    const sourceFiles = scanSourceDirectory(srcDir);
    expect(sourceFiles.length).toBeGreaterThan(0);

    // Verify non-component files are included in the scan
    const nonComponentFiles = sourceFiles.filter((f) => !f.includes('/components/'));
    expect(nonComponentFiles.length).toBeGreaterThan(0);
    expect(sourceFiles.some((f) => f.endsWith('App.tsx'))).toBe(true);

    const allViolations: AstViolation[] = [];
    for (const file of sourceFiles) {
      const violations = checkAstForForbiddenNouns(file);
      allViolations.push(...violations);
    }

    expect(
      allViolations,
      `Found forbidden nouns in source files:\n${allViolations
        .map((v) => `  ${v.file}:${v.line} [${v.noun}] -> "${v.text}"`)
        .join('\n')}`
    ).toEqual([]);
  });

  describe('Adversarial Mutation Tests: Proving Previously Missed Cases Now Fail', () => {
    it('catches forbidden nouns inside substituted template literals (TemplateHead, TemplateMiddle, TemplateTail)', () => {
      // 1. TemplateHead violation: `Chapter ${num}`
      const codeHead = 'const s = `Chapter ${1}`;';
      const vHead = checkAstForForbiddenNouns('/src/virtual_test.ts', codeHead);
      expect(vHead.length).toBeGreaterThan(0);
      expect(vHead[0].noun).toBe('Chapter');

      // 2. TemplateMiddle violation: `Prefix ${x} Council ${y}`
      const codeMiddle = 'const s = `Prefix ${x} Council ${y}`;';
      const vMiddle = checkAstForForbiddenNouns('/src/virtual_test.ts', codeMiddle);
      expect(vMiddle.length).toBeGreaterThan(0);
      expect(vMiddle[0].noun).toBe('Council');

      // 3. TemplateTail violation: `Prefix ${x} Reincarnate`
      const codeTail = 'const s = `Prefix ${x} Reincarnate`;';
      const vTail = checkAstForForbiddenNouns('/src/virtual_test.ts', codeTail);
      expect(vTail.length).toBeGreaterThan(0);
      expect(vTail[0].noun).toBe('Reincarnate');
    });

    it('catches forbidden nouns in files outside src/components (e.g. root src/ or src/lib/)', () => {
      const nonComponentCode = 'export const BAD_CANON_REF = "Canon";';
      const violations = checkAstForForbiddenNouns('/src/lib/external_service.ts', nonComponentCode);
      expect(violations.length).toBe(1);
      expect(violations[0].noun).toBe('Canon');
      expect(violations[0].file).toBe('/src/lib/external_service.ts');
    });
  });

  it('translates core terminology correctly between Verdell and Standard modes', () => {
    expect(translate('council', 'verdell')).toBe('Council');
    expect(translate('council', 'standard')).toBe('Team Review');

    expect(translate('past_lives', 'verdell')).toBe('Past Lives');
    expect(translate('past_lives', 'standard')).toBe('Archived Specialists');

    expect(translate('canon', 'verdell')).toBe('Canon');
    expect(translate('canon', 'standard')).toBe('Established Facts');

    expect(translate('prime', 'verdell')).toBe('Prime Artifact');
    expect(translate('prime', 'standard')).toBe('Key Artifact');

    expect(translate('chapter', 'verdell')).toBe('Chapter');
    expect(translate('chapter', 'standard')).toBe('Phase');

    expect(translate('agent', 'verdell')).toBe('Collaborator');
    expect(translate('agent', 'standard')).toBe('Specialist');
  });

  it('provides fallback for unknown keys', () => {
    expect(translate('unknown_term', 'verdell', 'Custom Fallback')).toBe('Custom Fallback');
    expect(translate('unknown_term', 'standard')).toBe('unknown_term');
  });

  it('all defined lexicon terms have both verdell and standard entries', () => {
    for (const [key, mapping] of Object.entries(UI_LEXICON) as [string, { verdell: string; standard: string }][]) {
      expect(mapping.verdell, `Key "${key}" missing verdell translation`).toBeTruthy();
      expect(mapping.standard, `Key "${key}" missing standard translation`).toBeTruthy();
    }
  });
});
