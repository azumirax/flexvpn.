"use client";

import { Moved } from "../../components/sections";

// The gift list is a section of the orders page; filters (?purchaser=, ?beneficiary=) carry over.
export default function MovedPage() {
  return <Moved to="/orders#gifts" />;
}
