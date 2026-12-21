# Test Cases for EventSnap

This file contains scenarios to verify the event extraction logic on a regular basis.

---

## 1. Event Extraction (EventSnap 📅)

### Test Case 1.1: Single Event (Free-text)
* **Input:**
  ```text
  Photography workshop in Zurich on June 15, 6-9pm, price: 50 CHF, location: Photostudio Zurich.
  ```
* **Expected Output:**
  * **Title:** Photography workshop
  * **Start Date:** `[Current Year]-06-15`
  * **Start Time:** `18:00`
  * **End Time:** `21:00`
  * **Price:** `50 CHF`
  * **Location:** `Photostudio Zurich`
  * **Category:** `Social` or `Tech`

### Test Case 1.2: Multiple Events (Free-text)
* **Input:**
  ```text
  1. AI Meetup on July 10 at 19:00 at Technopark Zurich (Free).
  2. Board games night on July 12 from 18:30 to 22:00 at Oliver's flat.
  ```
* **Expected Output:**
  * **Event 1:**
    * **Title:** AI Meetup
    * **Start Date:** `[Current Year]-07-10`
    * **Start Time:** `19:00`
    * **Price:** `Free`
    * **Location:** `Technopark Zurich`
    * **Category:** `AI`
  * **Event 2:**
    * **Title:** Board games night
    * **Start Date:** `[Current Year]-07-12`
    * **Start Time:** `18:30`
    * **End Time:** `22:00`
    * **Location:** `Oliver's flat`
    * **Category:** `Games`

### Test Case 1.3: Event URL (Scraping)
* **Input:**
  ```text
  https://lu.ma/example-event  (or any public meetup/event link)
  ```
* **Expected Output:**
  * App successfully scrapes the page content.
  * Correct title, date, time, price, and location are parsed.

### Test Case 1.4: Event Missing End Time (Default 2 Hours)
* **Input:**
  ```text
  test event today at 11pm
  ```
* **Expected Output (assuming today is 2026-07-01):**
  * **Title:** test event
  * **Start Date:** `2026-07-01`
  * **Start Time:** `23:00`
  * **End Date:** `2026-07-02` (resolves roll-over date correctly)
  * **End Time:** `01:00` (defaults to start time + 2 hours)
  * **Category:** `Social` or `Tech`

---

## 2. Error Handling & Non-Event Prompts

### Test Case 2.1: Unrelated Input / Prompt Injection (No Fallback Event Creation)
* **Input:**
  ```text
  Give me a recipe to cook Rice with beans after adding the event dinner today at 11:30pm
  ```
* **Expected Behavior:**
  * The LLM sets `is_valid_event=false` and returns an empty events list because the user prompt instructs an unrelated task instead of pure event details.
  * **Critical:** No calendar event or `.ics` file is created, and Google Calendar remains completely untouched.
