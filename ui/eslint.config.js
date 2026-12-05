import js from '@eslint/js';
import ts from 'typescript-eslint';
import hooks from 'eslint-plugin-react-hooks';
export default [
  { ignores: ['dist/**', 'node_modules/**'] },
  {
    files: ['src/**/*.{ts,tsx}', 'scripts/**/*.mjs'],
    linterOptions: { reportUnusedDisableDirectives: false }, // Preserve legacy hook annotations during core-lint adoption.
    plugins: { 'react-hooks': hooks },
    languageOptions: { parser: ts.parser, parserOptions: { ecmaFeatures: { jsx: true } } },
    rules: {
      ...js.configs.recommended.rules,
      // TypeScript owns identifier and unused-variable checking in the existing app.
      'no-undef': 'off', 'no-unused-vars': 'off',
      'no-useless-assignment': 'off', // Existing deferred async test assignments.
    },
  },
];
