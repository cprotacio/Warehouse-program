# Warehouse Parts Scanner & Inventory Automation System

An end-to-end warehouse operations web and mobile application built with **Python, Streamlit, and PostgreSQL** to eliminate manual binning bottlenecks, automate order routing, and maintain real-time bin location visibility in low-connectivity environments.

## Problem Solved
In high-volume automotive parts receiving, manual PDF check-offs, unbinned stock blind spots, and intermittent warehouse Wi-Fi cause delays and double-handling. This tool digitises the entire receiving-to-putaway workflow.

## Key Features
* **Automated Binning Report Check-Off (`PyMuPDF`):** Parses PDF coordinate layouts to extract part numbers, quantities, and order lines, generating live annotated PDFs as parts are scanned.
* **Smart Order & Stock Routing:** Automatically detects customer orders (`ROJ` / `...J`) for delivery tracking while queuing general stock for mobile bin allocation.
* **Mobile Camera Barcode & 2D DataMatrix Scanning (`ZXing`):** Strips OEM AIAG/GS1 prefixes (GM, Honda, Subaru, BMW, Isuzu, Land Rover) from phone camera scans to assign bin locations on the warehouse floor.
* **Hybrid Cloud + Offline Architecture (`PostgreSQL` & Local Fallback):** Syncs desktop and mobile devices in real time via Neon PostgreSQL while automatically falling back to local JSON/CSV storage during Wi-Fi dropouts.
* **Master Inventory & Audit Search:** Unified search across saved bin locations, active/archived receiving logs, delivery orders, and timestamped scan history.

## Tech Stack
* **Frontend:** Streamlit (Desktop & Mobile responsive UI)
* **Backend & Parsing:** Python, PyMuPDF (`fitz`), Pandas, `zxing-cpp`
* **Database:** PostgreSQL (Neon) with local offline caching
