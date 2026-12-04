# Maker sources

Public sources checked on **2026-12-03**. No account, upload, or order was used.

## SendCutSend

- The [materials catalog](https://sendcutsend.com/materials/), [sheet cutting services](https://sendcutsend.com/services/sheet-cutting/)
  and [sizing chart](https://sendcutsend.com/materials/min-max/) confirm flat sheet and plate cutting by
  laser, waterjet and CNC router. Gusset uses `SheetMetal` for these uniform-thickness parts. The
  [cutting-method FAQ](https://sendcutsend.com/faq/can-you-use-a-different-cutting-method-for-my-parts/)
  explains that SendCutSend chooses the method by stock, so Gusset reports it per SKU rather than making it a choice.
- The [agent index](https://sendcutsend.com/llms.txt) links the [ordering catalog](https://app.sendcutsend.com/sendcutsend-catalog.json)
  and [engineering specs](https://app.sendcutsend.com/sendcutsend-specs.json). Both feeds were generated
  on **2026-12-01** and agreed on 181 sheet/plate SKUs and one 6061 billet. The converter previously loaded
  the 92 metal sheets. It now also loads 46 plastic, 21 composite, 12 rubber/gasket and 10 wood/board SKUs.
  Those counts describe the checked feeds, not fixed lists. Colors/finishes with distinct names stay distinct.
- New **flat-sheet** materials in those feeds are ABS, acrylic, Delrin, HDPE, Mylar, polycarbonate,
  polyethylene foam, polypropylene and UHMW (plastics), ACM, carbon fiber, G10/FR4 and linen phenolic
  (composites), Baltic birch plywood, chipboard, hardboard and MDF (wood/board), and rubberized cork,
  Garlock BLUE-GARD, neoprene, fabric-reinforced neoprene, nitrile/Buna-N, VHB tape and Viton/FKM
  (rubber/gasket/adhesive). The specs supply thickness tolerances, minimum hole and edge distances,
  and maximum custom-quote sizes. The ordering feed says which gauges can be bent, tapped or
  countersunk. Six black and clear polycarbonate SKUs also support [bending](https://sendcutsend.com/faq/what-to-know-about-bending-polycarbonate/).
  Gusset reads their bend tooling and maximum angle, but does not check the vendor's minimum bend angle,
  CNC router inside corners, or minimum part size. It does not import the feed's mechanical properties for simulation.
- **Machined:** [CNC guidelines](https://sendcutsend.com/guidelines/cnc-machining/) and the
  [6061 billet page](https://sendcutsend.com/materials/cnc/6061-aluminum/) confirm 6061-T6 is still
  the only billet offered, with the already-modeled 0.5 × 0.5 × 0.5 to 7 × 7 × 12 inch envelope.
  **Tube / turning:** neither is listed as orderable in the public stock feed. A cached pricing page
  pictured Docol steel tube, but the [tube FAQ](https://sendcutsend.com/faq/do-you-cut-tubing-or-piping/)
  lists laser tube cutting as a waitlist and publishes no stock data for it. The
  [CNC service page](https://sendcutsend.com/services/cnc-machining/) lists turning as coming soon.
- The feed host's [robots file](https://app.sendcutsend.com/robots.txt) allows both JSON endpoints.
  The catalog and specs are downloaded at runtime only. In line with the
  [terms](https://sendcutsend.com/terms-of-service/), Gusset does not ship a copy or automate orders.

## Fabworks

- [Homepage](https://www.fabworks.com/), [FAQ](https://www.fabworks.com/faq) and [guidelines](https://www.fabworks.com/resources/guidelines/overview)
  confirm the Ventura shop, US and Canada shipping, sheet cutting and forming, straight tube cutting,
  finishing and hole operations, accepted file types, and typical standard laser-cut shipping lead time.
  The [quote page](https://www.fabworks.com/quotes/new) is a manual handoff. Gusset exports files, not uploads.
- [Agent index](https://www.fabworks.com/llms.txt) publishes the [stock catalog](https://www.fabworks.com/llms/catalog.json)
  and [engineering specs](https://www.fabworks.com/llms/specs.json). Each feed reported `generatedAt: 2026-11-26`.
  The catalog listed 49 sheet gauges across 5052-H32, 6061-T6, 7075-T6, 1008, A36, G90 and 304-2B, and
  103 round, square or rectangular tube profiles in 6061-T6, A513 and A519. Gusset downloads these feeds at
  runtime and uses the latest valid local copy, not those counts or a shipped snapshot.
- The catalog supplies sheet blank sizes and tube profile dimensions, walls and corner radii where listed.
  Specs supply sheet stock thickness tolerances, minimum feature sizes, and bendable gauges with their 90° tooling
  dimensions, K-factors, maximum bend angles and lengths. Quote tolerances are not stock tolerances.
  A per-gauge hole-to-bend limit is not in the feeds. Gusset keeps its generic estimate for that check.
  The advertised 176-inch finished tube length is not a stock stick length and per-profile stick lengths are absent.
  Fabworks' published process and stock limits that do not fit Gusset's current stock model (for example,
  sheet minimum part sizes and tube shipping limits) stay in its [size guide](https://www.fabworks.com/resources/guidelines/max-part-size).
- The [robots file](https://www.fabworks.com/robots.txt) and [terms](https://www.fabworks.com/resources/general/termsofservice)
  were checked for the read-only feed integration. No automated quoting, cart or payment integration was added.

## TraceFrame

- [Capabilities](https://traceframe.ai/#capabilities) and [Processes](https://traceframe.ai/#resources/processes)
  describe hand wet layup, room-temperature vacuum-bag cure, trimming, drilling, sanding and polishing.
  PLA/PETG are used for tooling and are not offered as finished-part materials. Prepreg oven cure and CNC foam
  tooling are listed as planned, not current capabilities.
- The [Materials guide](https://traceframe.ai/#resources/materials) lists 200 g/m² 3K carbon fiber and
  100 g/m² E-glass, both 2×2 twill, used with Gurit Ampreg 30 epoxy and Ampreg 3X Standard Hardener.
  The shop offers carbon, glass or a mixed layup, not fixed sheet gauges or stocked tubes.
- [Getting Started](https://traceframe.ai/#resources/getting-started) describes STEP/IGES quote input and at least
  two plies for an instant quote. The [design guide](https://traceframe.ai/#resources/design-guides) lists a
  508 × 1100 × 152.4 mm instant-quote envelope, 3 mm minimum notch width, 3.18 mm minimum tool-side corner
  radius and 2° minimum sliding-wall draft relative to the pull direction. No general finished-part tolerance
  or fixed cured laminate thickness table was published in the guides. Gusset lists the applicable materials
  and process for reference without applying those limits to sheet metal, printing or another builder.
