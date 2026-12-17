import React from "react";
import { renderToString } from "react-dom/server";
import { App } from "./App";
import { Article } from "./Article";
import { Playground } from "./Playground";
import { Lab } from "./Lab";
export function render(path) {
  return renderToString(
    <App path={path} pageComponents={{ Article, Playground, Lab }} />,
  );
}
