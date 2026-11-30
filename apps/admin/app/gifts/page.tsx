"use client";

import { Moved } from "../../components/sections";

// Gifts are orders bought for someone else: the orders list filters them.
export default function MovedPage() {
  return <Moved to="/orders?gift=true" />;
}
