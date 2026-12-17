import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";
import prettier from "eslint-config-prettier/flat";
export default defineConfig([
  ...nextVitals,
  ...nextTs,
  prettier,
  globalIgnores([
    ".next/**",
    ".next-export/**",
    "reference/**",
    "out/**",
    "public/prototype/**",
    "public/resources/live-02/**",
    "public/resources/lessons/**/*.min.js",
    "next-env.d.ts",
  ]),
]);
