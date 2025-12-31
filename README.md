# Zillow Deal Hunter

A tool that scrapes Zillow listings and uses AI to analyze them for investment potential. It scores each property based on listing data AND property photos, providing a verdict (BUY, CONSIDER, or PASS) based on configurable criteria.

## Features

- Scrapes listings from any Zillow search URL
- Fetches full property details including all photos
- AI-powered visual analysis using Gemini 3 (or other vision-capable LLMs)
- 4-phase workflow with progress bars
- Crash-safe: saves after each listing
- Caches results to avoid redundant API calls
- Filters out unwanted zip codes
- Outputs ranked results to terminal and CSV

## How It Works

The script runs in 4 phases:

```
📍 PHASE 1/4: Scrape search results from Zillow
📍 PHASE 2/4: Fetch full details + photos for each listing
📍 PHASE 3/4: AI analysis with vision model
📍 PHASE 4/4: Generate ranked results
```

Each listing is saved to a local database (`output/listings_db.json`) with status tracking:
- `unevaluated` - Scraped but not yet analyzed
- `evaluated` - Analysis complete

If interrupted, the script resumes from where it left off.

## Requirements

- Python 3.8+
- Apify account (for Zillow scraping)
- OpenRouter account (for AI analysis)

## Installation

```bash
cd zillow-deal-hunter
pip install pandas pyyaml tabulate apify-client openai python-dotenv tqdm
```

## Setup

### 1. Create an Apify Account

Apify is used to scrape Zillow listings.

1. Go to [https://apify.com](https://apify.com) and click "Sign up"
2. Create an account (free tier includes $5/month in credits)
3. Navigate to [Settings > Integrations](https://console.apify.com/account/integrations)
4. Copy your **Personal API Token**

**Note:** This tool uses two Apify actors:
- [Zillow Scraper](https://apify.com/maxcopell/zillow-scraper) - For search results
- [Zillow Detail Scraper](https://apify.com/maxcopell/zillow-detail-scraper) - For full details + photos

### 2. Create an OpenRouter Account

OpenRouter provides access to various LLMs including Gemini, Claude, and GPT.

1. Go to [https://openrouter.ai](https://openrouter.ai) and click "Sign in"
2. Create an account using Google, GitHub, or email
3. Add credits at [https://openrouter.ai/credits](https://openrouter.ai/credits) ($5-10 is plenty to start)
4. Go to [https://openrouter.ai/keys](https://openrouter.ai/keys)
5. Click "Create Key" and copy your API key

### 3. Configure Environment Variables

```bash
cp .env.example .env
```

Edit `.env` and add your API keys:

```
APIFY_TOKEN=your_apify_token_here
OPENROUTER_API_KEY=your_openrouter_api_key_here
```

### 4. Configure Your Search

Edit `config.yaml` to set:

- **search.url**: Go to Zillow, apply your filters (location, price, property type), and copy the full URL
- **search.location_name**: A name for this search (used in output filenames)
- **search.max_items**: Number of listings to scrape (start low to save credits)
- **filters.skip_zip_codes**: Zip codes to exclude from analysis
- **analysis.include_images**: Set to `true` to enable photo analysis
- **analysis.max_images**: Number of photos to analyze per listing (more = higher cost)
- **analysis.prompt**: Customize the AI prompt to match your investment criteria

## Usage

### Full Run (All Phases)

```bash
python index.py
```

### Skip to AI Analysis (Phase 3)

If you already have listings scraped and just want to run/re-run the AI analysis:

```bash
python index.py --analyze
```

### Reset and Re-analyze

Reset all listings to unevaluated and run analysis:

```bash
python index.py --reset --analyze
```

### Show Results

Display the ranked results table without running any scraping:

```bash
python index.py --results
```

### CLI Options

| Flag | Description |
|------|-------------|
| `-c, --config` | Path to config file (default: config.yaml) |
| `--analyze` | Skip Phases 1-2, go straight to LLM analysis |
| `--reset` | Reset all listings to unevaluated before running |
| `--results` | Show evaluated results table only |

### Examples

```bash
# Full run with default config
python index.py

# Use a different config file
python index.py -c configs/newark.yaml

# Re-analyze all listings with a new prompt
python index.py --reset --analyze

# Quick check of current results
python index.py --results
```

## Output

Example terminal output:

```
Loaded 79 listings (45 evaluated, 34 unevaluated)

============================================================
📍 PHASE 1/4: Scraping listings from Zillow
============================================================
Phase 1: Saving listings: 100%|████████████| 79/79 [00:02<00:00]
✓ Phase 1 complete: 0 new, 79 existing, 0 skipped

============================================================
📍 PHASE 2/4: Fetching full details + photos
============================================================
✓ All listings already have details, skipping...

============================================================
📍 PHASE 3/4: AI Analysis
============================================================
Phase 3: AI Analysis:  45%|██████░░░░░| 15/34 [01:30<02:00] 123 Main St...
  🟢 BUY: 456 Oak Ave (Score: 85)

✓ Phase 3 complete: 34 analyzed, 0 errors
  Results: 3 BUY, 12 CONSIDER, 19 PASS

============================================================
📍 PHASE 4/4: Generating results
============================================================

📊 Database: 79 total, 79 evaluated, 0 unevaluated

====================================================================================================
ANALYSIS RESULTS (Ranked Best to Worst)
====================================================================================================
#  Address                         Price        Score  Verdict    Analysis
-  ------------------------------  ----------  ------  ---------  --------------------------------------------------
1  456 Oak Ave                     $925,000        85  BUY        Strong multi-family, photos show recent updates...
2  789 Pine St                     $850,000        72  CONSIDER   Good bones, exterior needs work visible in pics...
3  123 Main St                     $1,100,000      58  PASS       Overpriced, photos reveal deferred maintenance...
====================================================================================================

Full report saved to './output/JerseyCity_Deal_Report.csv'

✅ All phases complete!
```

## Database

All listings are stored in `output/listings_db.json`:

```json
{
  "zpid_12345678": {
    "status": "evaluated",
    "has_details": true,
    "address": "123 Main St",
    "price": 850000,
    "url": "https://zillow.com/...",
    "photos": ["url1", "url2", "url3"],
    "analysis": {
      "verdict": "CONSIDER",
      "score": 72,
      "analysis": "Good location but needs updates..."
    }
  }
}
```

## Configuration Reference

| Setting | Description |
|---------|-------------|
| `search.url` | Zillow search URL with your filters |
| `search.location_name` | Name for output files |
| `search.max_items` | Max listings to scrape |
| `filters.skip_zip_codes` | List of zip codes to skip |
| `analysis.model` | OpenRouter model ID (must support vision) |
| `analysis.include_images` | Enable photo analysis (true/false) |
| `analysis.max_images` | Max photos per listing to analyze |
| `analysis.prompt` | System prompt for AI analysis |
| `analysis.fields_to_analyze` | Listing fields to include in analysis |
| `output.directory` | Output folder path |
| `output.filename_template` | CSV filename template |
| `apify.search_actor_id` | Apify actor for search results |
| `apify.details_actor_id` | Apify actor for full details |

## Changing the AI Model

Edit `config.yaml` to use a different model. For image analysis, use a vision-capable model:

```yaml
analysis:
  model: "google/gemini-3-flash-preview"      # Gemini 3 (default)
  # model: "google/gemini-2.5-flash"          # Gemini 2.5
  # model: "anthropic/claude-sonnet-4"        # Claude
  # model: "openai/gpt-4o"                    # GPT-4o
```

See all available models at [https://openrouter.ai/models](https://openrouter.ai/models)

## Cost Estimates

| Component | Cost |
|-----------|------|
| Apify Search Scraper | ~$1.50 per 1,000 listings |
| Apify Details Scraper | ~$2.50 per 1,000 listings |
| OpenRouter (Gemini 3 Flash w/ images) | ~$0.02-0.05 per listing |

A typical run of 20 listings with images costs roughly $0.50-1.00 total.

## Error Handling

- If the LLM fails to analyze a listing, it stays as `unevaluated` and will retry on the next run
- The script saves after each listing, so you can interrupt with `Ctrl+C` safely
- Use `--analyze` to retry failed listings without re-scraping

## Disabling Image Analysis

If you want to save costs or use a non-vision model:

```yaml
analysis:
  include_images: false
```
