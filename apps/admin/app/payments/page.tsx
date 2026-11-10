"use client";

import { Masthead } from "../../components/console";
import { ReviewQueue } from "../../components/review-queue";
import { routeFor } from "../../lib/routes";

export default function Payments() {
  const help = routeFor("/payments")?.help;
  return (
    <>
      <Masthead
        title="بررسی پرداخت‌ها"
        help={help}
        lede="پرداخت‌هایی که تطبیق خودکار نشدند. هر مورد را باز کنید، رسید و پیامک را کنار هم ببینید و یکی از تصمیم‌های مجاز را ثبت کنید."
      />
      <ReviewQueue />
    </>
  );
}
