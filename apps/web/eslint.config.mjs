import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";
import prettier from "eslint-config-prettier/flat";

export default defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    rules: {
      // Authentication/recovery links intentionally reload; product navigation uses AppLink.
      "@next/next/no-html-link-for-pages": "off",
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            {
              group: [
                "**/agent/**",
                "**/memory/**",
                "**/../mcp-gateway/**",
                "@compass/mcp-gateway/**",
                "**/../home/**",
                "@compass/home/**",
              ],
              message: "Apps communicate through HTTP contracts.",
            },
          ],
        },
      ],
    },
  },
  prettier,
  globalIgnores([
    ".next/**",
    ".next-e2e/**",
    ".next-e2e-*/**",
    "next-env.d.ts",
    "src/generated/**",
  ]),
]);
