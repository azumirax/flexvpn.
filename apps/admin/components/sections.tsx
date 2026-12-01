"use client";

// One page, several related sections (tabs). Only the sections this admin may open are shown;
// each section still loads its data through its own permission-checked API calls. The URL hash
// (#key) selects a section, so a moved page's old address can open the right one.

import { useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { canOpenSection } from "../lib/routes";
import { Tabs } from "./finance";
import { useAdmin } from "./session";

export interface Section {
  key: string;
  title: string;
  allowed: boolean;
  render: () => ReactNode;
}

function fromHash(sections: readonly Section[]): string | null {
  const key = window.location.hash.slice(1);
  return sections.find((section) => section.key === key)?.key ?? null;
}

export function Sections({ sections }: { sections: readonly Section[] }) {
  const visible = sections.filter((section) => section.allowed);
  // undefined until the hash is read: no section mounts (and consumes the URL's filters) before
  // the one the address names.
  const [chosen, setChosen] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    const sync = () => setChosen(fromHash(visible));
    sync();
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the section list is static per page
  }, []);
  const current = visible.find((section) => section.key === chosen) ?? visible[0];
  if (chosen === undefined || !current) return null;
  const choose = (key: string) => {
    setChosen(key);
    window.history.replaceState(null, "", `#${key}`);
  };
  return (
    <>
      {visible.length > 1 ? (
        <Tabs tabs={visible.map((section) => [section.key, section.title] as const)} value={current.key} onChange={choose} />
      ) : null}
      {current.render()}
    </>
  );
}

// May this admin open the section whose own (hidden) route is `path`?
export function useSection(): (path: string) => boolean {
  const { profile } = useAdmin();
  return (path: string) => profile.is_owner || canOpenSection(path, profile.permissions);
}

// The old address of a page that is now a section elsewhere.
export function Moved({ to }: { to: string }) {
  const router = useRouter();
  useEffect(() => {
    const query = window.location.search;
    const [path, hash] = to.split("#");
    router.replace(`${path}${query}${hash ? `#${hash}` : ""}`);
  }, [router, to]);
  return null;
}
