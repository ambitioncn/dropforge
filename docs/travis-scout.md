# Travis Scout and preparation

## Scout (default)

- The headed browser reads rendered product cards and same-origin product/CTA paths. No feed retries, cart, login, checkout, or payment.
- Stable card text, SOLD OUT labels, and link/button changes create events. A Gateway automation checks for unseen event IDs about once per minute, batches up to eight in order, and sends a bounded Feishu DM diff. Unchanged pages stay quiet. The monitor itself never calls the messaging CLI.
- A displayed card or newly opened link does not prove stock, size, variant, or checkout availability. `shopify_visible` produces zero purchase candidates and rejects purchase policy configuration.

## Human gate

1. Boss replies with the exact product/style to pursue (preferably its public product URL). No page content or scheduled event can substitute for this confirmation.
2. Draft a product-specific plan: exact variant/size priorities, quantity, all-in cap, availability verification, checkout steps, session handoff for CAPTCHA/3DS, and no-duplicate-payment reconciliation. State every unknown. This is a proposal, not permission to buy.
3. Only after Boss explicitly approves that plan may a separately governed preparatory workflow be enabled. Any payment submission still needs explicit authorization; never bypass queues, CAPTCHA, rate limits, or purchase limits.

Current production state: Scout only; no purchase policy, no cart or checkout, purchase claims zero at initial deployment.
