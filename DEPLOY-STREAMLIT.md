# Deploying the live demo on Streamlit Community Cloud

`streamlit_app.py` at the repository root is a one-page public demo of Quote Comparator. It calls the
application layer directly, in the same process, so no separate API server is needed. This guide deploys it to
[Streamlit Community Cloud](https://share.streamlit.io) for free.

## What the demo does

- **Try with sample quotes** compares the four bundled Building 1 quotes with the built-in offline model. It never
  calls Gemini, so it always works and costs nothing.
- **Upload your own quotes** (2 to 6 PDFs) uses Gemini when a key is configured. Without a key, the offline model
  reads only the bundled sample PDFs, which can be downloaded from the page.
- Results show one card per insurer, the AI recommendation, open issues as flags, Excel and Word downloads,
  and **Ask the quotes** with cited answers.
- There are no identity fields, approvals, portfolio or operations views. Suggested clause matches are confirmed
  automatically, and all output stays marked DRAFT.

**Abuse limits**:
- Each browser session can run up to **3** comparisons with Gemini and ask up to **20** questions.
- Across all visitors, at most **60** model calls are made per day (`MAX_LLM_CALLS_PER_DAY`).
- When a limit is reached, the page shows a short message and the sample quotes keep working.

**Data**: uploads and results are kept in a temporary folder and are lost whenever the app restarts or goes to
sleep. Upload only synthetic quotes, never real client documents. The page says so in a banner.

## Before you start

- A GitHub account with access to this repository, with `streamlit_app.py` on branch `main`.
- Optional: a Google AI Studio API key for Gemini. Without it, the demo runs offline.

Nothing in the repository needs to change. Community Cloud installs the dependencies from `uv.lock`, which
includes Streamlit, and reads the theme from `.streamlit/config.toml`.

## Deploy, click by click

1. Open <https://share.streamlit.io> and choose **Continue with GitHub**. Authorize Streamlit when GitHub asks.
2. In your workspace, click **Create app** (top right).
3. When asked "Do you already have an app?", choose **Yup, I have an app**.
4. Fill in the form:
   - **Repository**: `varshanj-hub/insurance-quote-comparator`
   - **Branch**: `main`
   - **Main file path**: `streamlit_app.py`
   - **App URL** (optional): pick a subdomain, for example `quote-comparator`.
5. Click **Advanced settings**.
   - **Python version**: choose **3.12**. The project requires Python 3.12 or later.
   - **Secrets**: paste the block below with your own values. To run the demo offline only, leave the field empty.

     ```toml
     LLM_PROVIDER = "gemini"
     GOOGLE_API_KEY = "paste-your-google-api-key-here"
     EXTRACT_MODEL = "gemini-3.5-flash-lite"
     CHAT_MODEL = "gemini-3.5-flash-lite"
     MAX_LLM_CALLS_PER_DAY = 60
     ```

   - Click **Save**.
6. Click **Deploy**. The first build installs the dependencies and takes a few minutes. You can follow it in the
   log panel.

**About the secrets**:
- They are stored by Streamlit, not in the repository.
- The page never displays them, and error messages hide the key.
- The same template is in `.streamlit/secrets.toml.example`. For local runs, copy it to `.streamlit/secrets.toml`,
  which is git-ignored.

## Test the deployed app

1. The page opens with the header and the yellow "Live demo" banner. There is no sidebar or Streamlit menu.
   The footer says which model reads uploads: **AI provider: gemini** when the Gemini secrets are in effect,
   otherwise **AI provider: offline**. The key itself is never shown.
2. Click **Try with sample quotes**. Within a few seconds you should see:
   - four insurer cards, with Oasis Shield as the AI recommendation and Dune Line as the cheapest;
   - flag chips on some cards;
   - **Download Excel** and **Download Word**. Download both and open them.
3. Under **Ask the quotes**, click *What is the flood deductible for Dune Line?*. The answer should quote
   "5% of loss, minimum AED 25,000" with a source chip. Click the chip to see the passage and its page.
4. If you set a Gemini key: click **Start over with new quotes**, upload 2 to 6 synthetic quotation PDFs and click
   **Compare quotes**.

## Manage the app

- **Change secrets**: on share.streamlit.io, open the app's **⋮** menu, then **Settings → Secrets**. Edit, then
  **Save**. The new values apply on the next page load, without a reboot; check the "AI provider" footer.
- **Update the code**: push to `main`. Community Cloud redeploys automatically.
- **Logs and restarts**: open the app, then **Manage app** (bottom right) for logs and **Reboot app**.
- **Sleep**: apps without traffic for 12 hours go to sleep. The next visitor wakes the app with one click, and
  the demo data starts empty.

## Resources

Community Cloud gives an app roughly 690 MB to 2.7 GB of memory. In a local measurement, the demo used about
**210 MB** at peak: a `streamlit run` server comparing the four sample PDFs and answering one question.

## Run the demo locally

```bash
uv sync
uv run streamlit run streamlit_app.py
```

Settings come from `.streamlit/secrets.toml`, then environment variables and `.env`. Without any settings, the
demo uses the offline model.
