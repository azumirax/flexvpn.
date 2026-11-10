"use client";

// Display layer for spec §1.4 (Issue #89): digits that arrive inside data — plan names an admin
// typed with Persian digits, customer text, backend messages — are shown as 0-9. It rewrites only
// rendered text nodes and a few presentational attributes, never form fields, editable areas or
// values sent to the server; stored data is unchanged.
import { useEffect } from "react";

import { latinDigits } from "../lib/format";

const SKIP = "input, textarea, select, option, script, style, [contenteditable='true'], [data-raw-digits]";
const ATTRIBUTES = ["aria-label", "title", "placeholder", "alt"];

function fixText(node: Text) {
  const value = node.nodeValue;
  if (!value) return;
  const parent = node.parentElement;
  if (!parent || parent.closest(SKIP)) return;
  const next = latinDigits(value);
  if (next !== value) node.nodeValue = next;
}

function fixElement(element: Element) {
  if (element.closest(SKIP)) return;
  for (const name of ATTRIBUTES) {
    const value = element.getAttribute(name);
    if (value) {
      const next = latinDigits(value);
      if (next !== value) element.setAttribute(name, next);
    }
  }
}

function fixTree(root: Node) {
  if (root.nodeType === Node.TEXT_NODE) return fixText(root as Text);
  if (root.nodeType !== Node.ELEMENT_NODE) return;
  fixElement(root as Element);
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.nodeType === Node.TEXT_NODE) fixText(node as Text);
    else fixElement(node as Element);
  }
}

export function LatinDigits() {
  useEffect(() => {
    fixTree(document.body);
    const fixTitle = () => {
      const next = latinDigits(document.title);
      if (next !== document.title) document.title = next;
    };
    fixTitle();
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        if (record.type === "characterData") fixText(record.target as Text);
        else if (record.type === "attributes") fixElement(record.target as Element);
        else record.addedNodes.forEach(fixTree);
      }
      fixTitle();
    });
    observer.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRIBUTES });
    return () => observer.disconnect();
  }, []);
  return null;
}
