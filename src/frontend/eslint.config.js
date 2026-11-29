// Flat ESLint config for the browser code in src/frontend (CI job "lint").
// Run locally:  cd src/frontend && npm install && npx eslint .
import js from "@eslint/js";
import globals from "globals";

export default [
  { ignores: ["node_modules/", "dist/"] },
  js.configs.recommended,
  {
    files: ["**/*.js"],
    languageOptions: { ecmaVersion: 2022, sourceType: "module", globals: { ...globals.browser } },
    rules: { "no-unused-vars": "warn", "no-undef": "error" },
  },
];
