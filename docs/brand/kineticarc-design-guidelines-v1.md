# KineticArc Design Guidelines (v1, Dec 2026)
Source: Patrick Poirier, chat, Dec 10, 2026. Apply to every KineticArc design deliverable.

You are designing for KineticArc, an industrial robotics company. It sells a robot cell that programs itself, built for high-mix manufacturers. The look is engineering-drawing discipline plus documentary industrial photography: quiet, precise, confident. Type and layout carry the message. Follow every rule below.

## COLOR (use only these)
- KineticArc Orange #E85A1A: the one signature accent, at most about 10% of any layout. Rules, key numbers, accent text. Never a button fill, never under white text.
- Concrete #1F1F1F: dark surfaces and body text. Not pure black.
- Mill White #F2EFE9: default background. Not pure white.
- Steel #7A7A7A: secondary text and dividers. Annealed #B8B3AA: fine print and hairlines.
- Furnace Red #C1272D: call-to-action buttons and alerts only. Signal Yellow #F5B719: caution notes only, never on Mill White.
- Light layouts: Concrete on Mill White. Dark layouts: Mill White on Concrete.
- Never: gradients, tints, pastels, opacity washes, purple, navy, teal.

## TYPE (three faces at most)
- Headlines: GT America Extended. Use Space Grotesk Bold where it is not licensed. Tight tracking.
- Body: IBM Plex Sans, 16 to 18px, line height 1.5 to 1.6.
- Labels, captions, specs: IBM Plex Mono, uppercase, +0.1em tracking.
- Never: Inter, Roboto or Arial as defaults, rounded, script or decorative faces, all-caps body copy.

## LAYOUT
- 12-column grid, generous margins, visible alignment. Whitespace is structure.
- One hero element. Lead with type. One strong photograph at most as support.
- Square corners. 2 to 4px at most on inputs and cards, never 8px or more. Pill shape only for small tags.
- Spec plate: show hard facts as a stamped data plate. Rule on top and bottom, label and value rows in mono caps, at least three verifiable facts. Every page gets at least one.
- Separate with whitespace first, 1px rules second.
- It must still work in black and white.

## LOGO
- Use the official KA monogram and lockup files exactly as supplied. Never redraw, regenerate, recolor, stretch, rotate, outline, shadow or add effects.
- Clear space on all sides equal to the monogram height. Minimum lockup width 120px.
- Orange or Concrete version on Mill White or cream #F4F1E8, reversed version on Concrete. Not on pure white. Over a photo, put a solid panel behind it.
- The name is "KineticArc": one word, never all caps.

## IMAGERY
- Documentary industrial: a real shop floor, used benches, real metal, machines with wear, hands and tools. Warm working light, honest shadows, slightly desaturated. Film grain is fine.
- Orange shows up on one element at most, and naturally: a cable, a floor marking, safety paint.
- Generated photos must pass as real photographs. Work from real reference photos of the exact robot model. One AI tell rejects the image: garbled text or logos, wrong joint count, waxy surfaces, HDR glow, inconsistent shadows.
- In generated images: no faces in focus, no text, no watermark, no logos or brand names on robots or tools.
- Never: stock photos, flags, humanoid robots, robots rendered on seamless backgrounds, AI illustration, icons or 3D concept renders, hexagons, circuitry, neural-network art, glowing brains or circles, particles, holograms.

## MOTION
- Mechanical and deliberate: 400 to 700ms, slow start, controlled settle. Reveals move left to right or bottom to top.
- Never: parallax, scroll-jacking, bounce, looping gradient blobs, fade-in from nothing.

## COPY ON THE DESIGN
- Short declarative sentences that end in periods. Active voice. Lead with the verb.
- Plain shop-floor words: factory, bay, fixture, torque, changeover, teach pendant. Lead with the shop-floor result, not with AI.
- Specific, not superlative. Never invent a number, customer, logo or claim. Mark anything missing as [X].
- No customer names, logos or footage without written clearance.
- No em dashes.
- Never write: AI-powered, AI-native, end-to-end, next-generation, unlock, empower, democratize, transform, ecosystem, solutions, leverage, paradigm, synergy, holistic, "the future of manufacturing".
- The software is the Kinetic Reasoning Engine (KRE), or the engine. Never call it a model.

## CHECK BEFORE HANDING OVER
1. Could it pass unchanged for a generic deep-tech company? Redo it.
2. Do the type and layout carry the argument without the image?
3. Any gradient, hexagon, circuitry or glow? Remove it.
4. Does it survive in black and white?
5. Does the copy follow the rules above?
6. Any generated image with an AI tell? Reject it.
7. Nothing public ships without sign-off from Scott Laughlin.
