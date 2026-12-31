"use strict";
// Lint config (ESLint 9 flat config).   npx eslint .
const node = Object.fromEntries([
  "require", "module", "exports", "__dirname", "__filename", "process", "Buffer", "console", "URL", "URLSearchParams",
  "fetch", "FormData", "Blob", "AbortSignal", "AbortController", "TextEncoder", "TextDecoder", "structuredClone",
  "setTimeout", "clearTimeout", "setInterval", "clearInterval", "setImmediate", "queueMicrotask",
].map((g) => [g, "readonly"]));

module.exports = [
  {
    files: ["**/*.js"],
    languageOptions: { ecmaVersion: 2024, sourceType: "commonjs", globals: node },
    rules: {
      "no-var": "error",
      "prefer-const": "error",
      eqeqeq: ["error", "always", { null: "ignore" }],
      "no-unused-vars": ["error", { argsIgnorePattern: "^_", caughtErrors: "none" }],
      "no-implicit-globals": "error",
      "no-eval": "error",
      "no-new-func": "error",
      "no-throw-literal": "error",
      "no-promise-executor-return": "error",
      "require-await": "off",
    },
  },
];
