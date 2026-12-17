import React from "react";
import { createRoot, hydrateRoot } from "react-dom/client";
import { App } from "./App";
import "./theme.css";
const root = document.getElementById("root"),
  path =
    location.pathname.match(
      /\/(?:topics|decision-output-lab|playground)\/[^/]*$|\/components\.html$/,
    )?.[0] ?? "/";
if (root.hasChildNodes()) hydrateRoot(root, <App path={path} />);
else createRoot(root).render(<App path={path} />);
