# Lightspeed Value Checker (SWGOH)

A lightweight, Star Wars-themed web app that compares a *Star Wars: Galaxy of Heroes* roster against active and upcoming Lightspeed Bundles from [`swgoh.gg/packs/`](https://swgoh.gg/packs/) so you can see whether a pack actually gives meaningful relic, gear, or star upgrades before spending money.

**Repository:** [https://github.com/1EarEngineer/SWGOH](https://github.com/1EarEngineer/SWGOH)

## Features

* **Auto-Queried Active Bundles:** Evaluates active Lightspeed Bundles automatically, ranks the highest-upgrade bundles at the top (**Best Upgrades For Your Roster**), and separates zero-upgrade bundles into **Do Not Purchase — No Upgrades**.
* **Ally Code & `swgoh.gg` URL Input:** Accepts a 9-digit ally code (with or without dashes) or a `swgoh.gg/p/<code/>` profile URL, plus quick-load sample rosters for testing.
* **Unit-by-Unit Breakdown:** Shows each character or ship's current state, target relic or star count, and net gain—along with a direct `swgoh.gg` `#against-my-roster` comparison link.
* **Auto-Detected Store Currency & Selector:** Detects your regional currency from browser locale/timezone with a dropdown to switch currencies (`USD`, `EUR`, `GBP`, `CAD`, `AUD`, `JPY`, `BRL`, `MXN`, `INR`, `KRW`) or re-run auto-detection.
* **Auto / Mobile / Desktop Layout Mode:** Adapts automatically to screen width or lets you force **Mobile** or **Desktop** view.

## Disclaimer

This is an unofficial fan utility. *Star Wars*, *Star Wars: Galaxy of Heroes*, and related names and assets belong to Lucasfilm Ltd., Disney, Electronic Arts, and Capital Games.
