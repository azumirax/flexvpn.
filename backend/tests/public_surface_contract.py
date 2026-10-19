"""Explicitly reviewed non-admin HTTP operations.

Any addition to this set is a security-boundary change that requires deliberate review.
"""

HTTP_METHODS = frozenset({"delete", "get", "head", "options", "patch", "post", "put", "trace"})

REVIEWED_NON_ADMIN_OPERATIONS = frozenset(
    {
        ("/health/live", "GET"),
        ("/health/ready", "GET"),
        ("/webhooks/sms/{device_id}", "POST"),
        ("/customer/payment/session", "POST"),
        ("/customer/payment/checkout", "GET"),
        ("/customer/payment/receipt", "POST"),
        # Phase 6: same session-pinned payment-only scope (acknowledgment, late path, support).
        ("/customer/payment/acknowledge", "POST"),
        ("/customer/payment/bank-icon", "GET"),
        ("/customer/payment/late-claim", "POST"),
        ("/customer/payment/late-receipt", "POST"),
        ("/customer/payment/support", "POST"),
        # P5 Part 3 (reviewed): commercial name + Latin wordmark only, for page titles/headers.
        ("/public/brand", "GET"),
    }
)


def non_admin_operations(paths: dict[str, object]) -> set[tuple[str, str]]:
    operations: set[tuple[str, str]] = set()
    for path, definition in paths.items():
        if path.startswith("/admin/") or not isinstance(definition, dict):
            continue
        operations.update(
            (path, method.upper()) for method in definition if method.casefold() in HTTP_METHODS
        )
    return operations
