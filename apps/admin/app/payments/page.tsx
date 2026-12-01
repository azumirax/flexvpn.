"use client";

import { Masthead } from "../../components/console";
import { ReviewQueue } from "../../components/review-queue";
import { routeFor } from "../../lib/routes";
import { useCan } from "../../components/finance";
import UnmatchedCredits from "../../components/pages/unmatched-credits";
import { Sections, useSection } from "../../components/sections";

function Review() {
  const help = routeFor("/payments")?.help;
  return (
    <>
      <Masthead
        title="بررسی پرداخت‌ها"
        help={help}
        lede="پرداخت‌هایی که سیستم نتوانست خودکار تأیید کند. هر مورد را باز کنید، رسید و پیامک را کنار هم ببینید و یکی از تصمیم‌های مجاز را ثبت کنید."
      />
      <ReviewQueue />
    </>
  );
}

export default function PaymentsPage() {
  const can = useCan();
  const allowed = useSection();
  return (
    <Sections
      sections={[
        { key: "review", title: "بررسی پرداخت‌ها", allowed: can("payment_review.read"), render: () => <Review /> },
        { key: "unmatched", title: "واریزهای بدون سفارش", allowed: allowed("/unmatched-credits"), render: () => <UnmatchedCredits /> },
      ]}
    />
  );
}
