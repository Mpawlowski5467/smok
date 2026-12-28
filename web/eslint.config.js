import js from '@eslint/js';
import globals from 'globals';
import reactHooks from 'eslint-plugin-react-hooks';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  { ignores: ['node_modules/**', 'test-results/**', 'playwright-report/**'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    rules: {
      // Server payloads are untyped JSON (`Data = Record<string, any>`) by design.
      '@typescript-eslint/no-explicit-any': 'off',
      // `const { omitted, ...rest } = value` is how fields are dropped from payloads.
      '@typescript-eslint/no-unused-vars': ['error', { ignoreRestSiblings: true }],
      // A state setter named like a timer or network global silently replaces it for
      // the rest of the component.
      'no-restricted-syntax': [
        'error',
        {
          selector:
            ':matches(VariableDeclarator > Identifier.id, ArrayPattern > Identifier, :function > Identifier.params)[name=/^(setTimeout|setInterval|clearTimeout|clearInterval|requestAnimationFrame|fetch)$/]',
          message: 'Do not shadow a timer or network global; rename the local.',
        },
      ],
    },
  },
  {
    files: ['src/**/*.{ts,tsx}'],
    languageOptions: { globals: globals.browser },
    plugins: { 'react-hooks': reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,
      'react-hooks/exhaustive-deps': 'warn',
      // Advisory until the remaining fetch-on-mount and reset-on-change effects are
      // restructured; every other React Compiler readiness rule stays an error.
      'react-hooks/set-state-in-effect': 'warn',
    },
  },
  {
    files: ['tests/**/*.ts', '*.config.{js,ts}'],
    languageOptions: { globals: globals.node },
  },
);
