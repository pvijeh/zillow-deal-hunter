import os
import json
import yaml
import hashlib
import pandas as pd
from pathlib import Path
from dotenv import load_dotenv
from tabulate import tabulate
from tqdm import tqdm
from apify_client import ApifyClient
from openai import OpenAI

# Load environment variables from .env file
load_dotenv()


def load_config(config_path="config.yaml"):
    """Load configuration from YAML file."""
    with open(config_path, "r") as f:
        return yaml.safe_load(f)


def get_listings_db_path(config):
    """Get path to the listings database file."""
    output_dir = Path(config["output"]["directory"])
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir / "listings_db.json"


def load_listings_db(config):
    """Load existing listings database."""
    db_path = get_listings_db_path(config)
    if db_path.exists():
        with open(db_path, "r") as f:
            return json.load(f)
    return {}


def save_listings_db(db, config):
    """Save listings database to disk."""
    db_path = get_listings_db_path(config)
    with open(db_path, "w") as f:
        json.dump(db, f, indent=2)


def save_listing_to_db(db, listing_key, listing_data, config):
    """Save a single listing to the database and persist."""
    db[listing_key] = listing_data
    save_listings_db(db, config)


def get_listing_key(listing):
    """Generate a unique cache key for a listing."""
    # Use zpid if available, otherwise hash the URL or address
    zpid = listing.get("zpid")
    if zpid:
        return f"zpid_{zpid}"

    url = listing.get("url") or listing.get("detailUrl") or ""
    if url:
        return f"url_{hashlib.md5(url.encode()).hexdigest()}"

    address = get_nested(listing, "address", "streetAddress", default="")
    if not address:
        address = listing.get("streetAddress", "")
    zipcode = get_nested(listing, "address", "zipcode", default="")
    if not zipcode:
        zipcode = listing.get("zipcode", "")
    return f"addr_{hashlib.md5(f'{address}_{zipcode}'.encode()).hexdigest()}"


def get_nested(data, *keys, default=None):
    """Safely get nested dictionary values."""
    for key in keys:
        if isinstance(data, dict):
            data = data.get(key, default)
        else:
            return default
    return data


def extract_listing_fields(listing, fields):
    """Extract specified fields from a listing for analysis."""
    field_mapping = {
        "streetAddress": lambda l: get_nested(l, "address", "streetAddress") or l.get("streetAddress"),
        "zipcode": lambda l: get_nested(l, "address", "zipcode") or l.get("zipcode"),
        "city": lambda l: get_nested(l, "address", "city") or l.get("city"),
        "state": lambda l: get_nested(l, "address", "state") or l.get("state"),
        "price": lambda l: l.get("price") or l.get("unformattedPrice"),
        "bedrooms": lambda l: l.get("bedrooms") or l.get("beds"),
        "bathrooms": lambda l: l.get("bathrooms") or l.get("baths"),
        "homeType": lambda l: l.get("homeType") or l.get("propertyType"),
        "description": lambda l: l.get("description"),
        "livingArea": lambda l: l.get("livingArea") or l.get("livingAreaValue"),
        "lotSize": lambda l: l.get("lotSize") or l.get("lotAreaValue"),
        "yearBuilt": lambda l: l.get("yearBuilt"),
    }

    lines = []
    for field in fields:
        if field in field_mapping:
            value = field_mapping[field](listing)
            if value is not None:
                # Convert camelCase to readable format
                label = "".join(" " + c if c.isupper() else c for c in field).strip().title()
                lines.append(f"{label}: {value}")

    return "\n".join(lines)


def extract_photo_urls(listing, max_images=5):
    """Extract photo URLs from a listing."""
    photos = []

    # Try different possible photo fields from various scraper formats
    # Format 1: photos array with url field
    if "photos" in listing and isinstance(listing["photos"], list):
        for photo in listing["photos"][:max_images]:
            if isinstance(photo, dict):
                url = photo.get("url") or photo.get("mixedSources", {}).get("jpeg", [{}])[0].get("url")
                if url:
                    photos.append(url)
            elif isinstance(photo, str):
                photos.append(photo)

    # Format 2: responsivePhotos array
    if not photos and "responsivePhotos" in listing:
        for photo in listing["responsivePhotos"][:max_images]:
            if isinstance(photo, dict):
                # Get the largest image available
                mixed = photo.get("mixedSources", {})
                jpegs = mixed.get("jpeg", [])
                if jpegs:
                    # Get highest resolution
                    url = jpegs[-1].get("url") if jpegs else None
                    if url:
                        photos.append(url)

    # Format 3: originalPhotos or hiResImageLink
    if not photos and "originalPhotos" in listing:
        for photo in listing["originalPhotos"][:max_images]:
            if isinstance(photo, dict) and photo.get("url"):
                photos.append(photo["url"])
            elif isinstance(photo, str):
                photos.append(photo)

    # Format 4: imgSrc for single image
    if not photos and listing.get("imgSrc"):
        photos.append(listing["imgSrc"])

    # Format 5: image or images field
    if not photos and listing.get("image"):
        photos.append(listing["image"])
    if not photos and listing.get("images"):
        imgs = listing["images"]
        if isinstance(imgs, list):
            photos.extend(imgs[:max_images])

    return photos[:max_images]


def analyze_listing(client, listing, config):
    """Feeds listing data and images into the LLM for scoring."""
    fields = config["analysis"]["fields_to_analyze"]
    prop_details = extract_listing_fields(listing, fields)

    system_prompt = config["analysis"]["prompt"]
    model = config["analysis"]["model"]
    include_images = config["analysis"].get("include_images", False)
    max_images = config["analysis"].get("max_images", 5)

    # Build the message content
    user_content = []

    # Add text content
    user_content.append({
        "type": "text",
        "text": f"Evaluate this listing:\n{prop_details}"
    })

    # Add images if enabled
    if include_images:
        photo_urls = extract_photo_urls(listing, max_images)
        if photo_urls:
            for url in photo_urls:
                user_content.append({
                    "type": "image_url",
                    "image_url": {"url": url}
                })

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        )
        # Parse JSON from response (handle markdown code blocks if present)
        content = response.choices[0].message.content
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0]
        elif "```" in content:
            content = content.split("```")[1].split("```")[0]
        return json.loads(content.strip())
    except Exception as e:
        print(f"AI Error: {e}")
        return {"verdict": "ERROR", "score": 0, "analysis": str(e)}


def scrape_search_results(apify_client, config):
    """Scrape listing URLs from Zillow search results."""
    location = config["search"]["location_name"]
    search_url = config["search"]["url"]
    max_items = config["search"]["max_items"]
    actor_id = config["apify"].get("search_actor_id", "maxcopell/zillow-scraper")

    print(f"Searching Zillow for {location} (this may take 1-2 minutes)...")

    run_input = {
        "searchUrls": [{"url": search_url}],
        "maxItems": max_items,
    }

    run = apify_client.actor(actor_id).call(run_input=run_input)
    items = apify_client.dataset(run["defaultDatasetId"]).list_items().items

    print(f"Found {len(items)} listings in search results.")
    return items


def fetch_listing_details(apify_client, listing_urls, config):
    """Fetch full details including photos for each listing."""
    actor_id = config["apify"].get("details_actor_id", "maxcopell/zillow-detail-scraper")

    if not listing_urls:
        return []

    print(f"Fetching details for {len(listing_urls)} listings (this may take a few minutes)...")

    run_input = {
        "startUrls": [{"url": url} for url in listing_urls],
    }

    run = apify_client.actor(actor_id).call(run_input=run_input)
    items = apify_client.dataset(run["defaultDatasetId"]).list_items().items

    print(f"Retrieved details for {len(items)} listings.")
    return items


def get_listing_url(listing):
    """Extract the URL from a listing."""
    return listing.get("url") or listing.get("detailUrl") or listing.get("hdpUrl")


def get_listing_address(listing):
    """Extract address from various listing formats."""
    address = get_nested(listing, "address", "streetAddress")
    if not address:
        address = listing.get("streetAddress") or listing.get("address")
        if isinstance(address, dict):
            address = address.get("streetAddress", "Unknown")
    return address or "Unknown"


def get_listing_zipcode(listing):
    """Extract zipcode from various listing formats."""
    zipcode = get_nested(listing, "address", "zipcode")
    if not zipcode:
        zipcode = listing.get("zipcode", "")
    return zipcode or ""


def should_skip_listing(listing, config):
    """Check if listing should be skipped based on filters."""
    skip_zips = config["filters"].get("skip_zip_codes", [])
    zip_code = get_listing_zipcode(listing)
    return zip_code in skip_zips


def print_results_table(results):
    """Print a formatted table of results ranked by score."""
    if not results:
        return

    # Sort by score (best to worst)
    sorted_results = sorted(results, key=lambda x: x.get("Score", 0) or 0, reverse=True)

    # Check if we have STR metrics
    has_str_metrics = any(r.get("STR_Metrics") for r in sorted_results)

    # Prepare table data with truncated fields for display
    table_data = []
    for i, r in enumerate(sorted_results, 1):
        verdict = r.get("Verdict", "N/A")
        # Add color indicators for verdicts
        if verdict == "BUY":
            verdict_display = "BUY"
        elif verdict == "CONSIDER":
            verdict_display = "CONSIDER"
        else:
            verdict_display = verdict

        # Truncate address
        address = r.get("Address", "Unknown")
        if len(address) > 25:
            address = address[:22] + "..."

        # Format price
        price = r.get("Price")
        if price:
            try:
                price_num = float(str(price).replace("$", "").replace(",", ""))
                price_str = f"${price_num/1000:.0f}k"
            except (ValueError, TypeError):
                price_str = str(price)
        else:
            price_str = "N/A"

        row = [i, address, price_str, r.get("Score", "N/A"), verdict_display]

        # Add STR metrics if available
        if has_str_metrics:
            metrics = r.get("STR_Metrics") or {}
            cash_flow = metrics.get("monthly_cash_flow")
            coc = metrics.get("cash_on_cash_return")
            dscr = metrics.get("dscr")

            cf_str = f"${cash_flow:,.0f}" if cash_flow else "N/A"
            coc_str = f"{coc:.1f}%" if coc else "N/A"
            dscr_str = f"{dscr:.2f}" if dscr else "N/A"

            row.extend([cf_str, coc_str, dscr_str])

        table_data.append(row)

    if has_str_metrics:
        headers = ["#", "Address", "Price", "Score", "Verdict", "Mo.CF", "CoC", "DSCR"]
    else:
        headers = ["#", "Address", "Price", "Score", "Verdict"]

    print("\n" + "=" * 100)
    print("ANALYSIS RESULTS (Ranked Best to Worst)")
    if has_str_metrics:
        print("Mo.CF = Monthly Cash Flow | CoC = Cash-on-Cash Return | DSCR = Debt Service Coverage Ratio")
    print("=" * 100)
    print(tabulate(table_data, headers=headers, tablefmt="simple"))
    print("=" * 100 + "\n")


def save_results(results, config):
    """Save results to CSV file."""
    if not results:
        print("No valid listings found.")
        return

    output_dir = Path(config["output"]["directory"])
    output_dir.mkdir(parents=True, exist_ok=True)

    location = config["search"]["location_name"]
    filename = config["output"]["filename_template"].format(location=location)
    output_path = output_dir / filename

    # Remove STR_Metrics dict for CSV (it's already flattened into separate columns)
    csv_results = []
    for r in results:
        csv_row = {k: v for k, v in r.items() if k != "STR_Metrics"}
        csv_results.append(csv_row)

    df = pd.DataFrame(csv_results)
    df = df.sort_values(by="Score", ascending=False)
    df.to_csv(output_path, index=False)

    # Print table to terminal
    print_results_table(results)

    print(f"Full report saved to '{output_path}'")


def main(config_path="config.yaml", skip_to_analysis=False, reset_all=False):
    # Load configuration
    config = load_config(config_path)

    # Get API keys from environment variables
    apify_token = os.environ.get("APIFY_TOKEN")
    openrouter_key = os.environ.get("OPENROUTER_API_KEY")

    if not apify_token and not skip_to_analysis:
        raise ValueError("APIFY_TOKEN environment variable is not set")
    if not openrouter_key:
        raise ValueError("OPENROUTER_API_KEY environment variable is not set")

    # Initialize clients
    apify_client = ApifyClient(apify_token) if apify_token else None
    openrouter_client = OpenAI(
        base_url="https://openrouter.ai/api/v1",
        api_key=openrouter_key,
    )

    # Load existing listings database
    listings_db = load_listings_db(config)

    # Reset all if requested
    if reset_all:
        print("Resetting all listings to unevaluated...")
        for k, v in listings_db.items():
            v["status"] = "unevaluated"
            v["analysis"] = None
        save_listings_db(listings_db, config)

    evaluated_count = sum(1 for v in listings_db.values() if v.get("status") == "evaluated")
    unevaluated_count = sum(1 for v in listings_db.values() if v.get("status") == "unevaluated")
    print(f"Loaded {len(listings_db)} listings ({evaluated_count} evaluated, {unevaluated_count} unevaluated)")

    # ===========================================
    # PHASE 1: Scrape and save listings
    # ===========================================
    if skip_to_analysis:
        print("\n" + "=" * 60)
        print("📍 PHASE 1/4: Scraping listings from Zillow")
        print("=" * 60)
        print("⏭️  Skipped (--analyze flag)")
    else:
        print("\n" + "=" * 60)
        print("📍 PHASE 1/4: Scraping listings from Zillow")
        print("=" * 60)

        search_results = scrape_search_results(apify_client, config)

        new_listings = 0
        skipped = 0
        existing = 0

        print(f"\nProcessing {len(search_results)} search results...")
        for listing in tqdm(search_results, desc="Phase 1: Saving listings", unit="listing"):
            address = get_listing_address(listing)
            listing_key = get_listing_key(listing)
            url = get_listing_url(listing)

            # Skip filtered zip codes
            if should_skip_listing(listing, config):
                skipped += 1
                continue

            # Check if already in database
            if listing_key in listings_db:
                existing += 1
            else:
                # Save new listing as unevaluated
                listing_data = {
                    "status": "unevaluated",
                    "has_details": False,
                    "address": address,
                    "zipcode": get_listing_zipcode(listing),
                    "price": listing.get("price") or listing.get("unformattedPrice"),
                    "url": url,
                    "bedrooms": listing.get("bedrooms") or listing.get("beds"),
                    "bathrooms": listing.get("bathrooms") or listing.get("baths"),
                    "homeType": listing.get("homeType") or listing.get("propertyType"),
                    "livingArea": listing.get("livingArea"),
                    "raw_data": listing,
                    "analysis": None,
                }
                save_listing_to_db(listings_db, listing_key, listing_data, config)
                new_listings += 1

        print(f"\n✓ Phase 1 complete: {new_listings} new, {existing} existing, {skipped} skipped")

    # ===========================================
    # PHASE 2: Fetch full details for unevaluated listings
    # ===========================================
    print("\n" + "=" * 60)
    print("📍 PHASE 2/4: Fetching full details + photos")
    print("=" * 60)

    if skip_to_analysis:
        print("⏭️  Skipped (--analyze flag)")
    else:
        # Get all unevaluated listings that need details
        unevaluated_keys = [
            k for k, v in listings_db.items()
            if v.get("status") == "unevaluated" and not v.get("has_details")
        ]

        if unevaluated_keys:
            urls_to_fetch = [listings_db[k]["url"] for k in unevaluated_keys if listings_db[k].get("url")]

            if urls_to_fetch:
                print(f"\nFetching details for {len(urls_to_fetch)} listings from Apify...")
                detailed_listings = fetch_listing_details(apify_client, urls_to_fetch, config)

                # Update database with detailed info - save each one incrementally
                updated_count = 0
                print(f"\nSaving details to database...")
                for detailed in tqdm(detailed_listings, desc="Phase 2: Saving details", unit="listing"):
                    detail_key = get_listing_key(detailed)
                    address = get_listing_address(detailed)

                    if detail_key in listings_db:
                        # Update existing entry with full details
                        listings_db[detail_key]["has_details"] = True
                        listings_db[detail_key]["raw_data"] = detailed
                        listings_db[detail_key]["description"] = detailed.get("description")
                        listings_db[detail_key]["yearBuilt"] = detailed.get("yearBuilt")
                        listings_db[detail_key]["lotSize"] = detailed.get("lotSize") or detailed.get("lotAreaValue")
                        listings_db[detail_key]["photos"] = extract_photo_urls(detailed, config["analysis"].get("max_images", 5))
                        # Save after each update
                        save_listings_db(listings_db, config)
                        updated_count += 1

                print(f"\n✓ Phase 2 complete: {updated_count} listings updated with details")
        else:
            print("✓ All listings already have details, skipping...")

    # ===========================================
    # PHASE 3: Evaluate unevaluated listings with LLM
    # ===========================================
    unevaluated = [(k, v) for k, v in listings_db.items() if v.get("status") == "unevaluated"]

    print("\n" + "=" * 60)
    print("📍 PHASE 3/4: AI Analysis")
    print("=" * 60)

    if unevaluated:
        include_images = config["analysis"].get("include_images", False)
        print(f"\nAnalyzing {len(unevaluated)} listings" + (" with images..." if include_images else "..."))

        buy_count = 0
        consider_count = 0
        pass_count = 0

        error_count = 0
        pbar = tqdm(unevaluated, desc="Phase 3: AI Analysis", unit="listing")
        for listing_key, listing_data in pbar:
            address = listing_data.get("address", "Unknown")
            raw_data = listing_data.get("raw_data", {})
            photo_count = len(listing_data.get("photos", []))

            # Update progress bar description
            short_addr = address[:25] + "..." if len(address) > 25 else address
            pbar.set_postfix_str(f"{short_addr}")

            # Run AI analysis
            ai_data = analyze_listing(openrouter_client, raw_data, config)

            # Only mark as evaluated if analysis succeeded
            verdict = ai_data.get("verdict")
            if verdict == "ERROR" or ai_data.get("score") == 0:
                error_count += 1
                tqdm.write(f"  ❌ ERROR: {address} - keeping as unevaluated")
                # Don't update status, leave as unevaluated for retry
                continue

            # Update listing with analysis and mark as evaluated
            listings_db[listing_key]["status"] = "evaluated"
            listings_db[listing_key]["analysis"] = ai_data
            save_listings_db(listings_db, config)

            if verdict == "BUY":
                buy_count += 1
                tqdm.write(f"  🟢 BUY: {address} (Score: {ai_data.get('score')})")
            elif verdict == "CONSIDER":
                consider_count += 1
            else:
                pass_count += 1

        successful = len(unevaluated) - error_count
        print(f"\n✓ Phase 3 complete: {successful} analyzed, {error_count} errors (will retry next run)")
        print(f"  Results: {buy_count} BUY, {consider_count} CONSIDER, {pass_count} PASS")
    else:
        print("✓ All listings already evaluated, skipping...")

    # ===========================================
    # PHASE 4: Generate results from all evaluated listings
    # ===========================================
    print("\n" + "=" * 60)
    print("📍 PHASE 4/4: Generating results")
    print("=" * 60)

    results = []
    for listing_key, listing_data in listings_db.items():
        if listing_data.get("status") != "evaluated":
            continue

        ai_data = listing_data.get("analysis", {})
        str_metrics = ai_data.get("str_metrics", {})

        result = {
            "Address": listing_data.get("address"),
            "Price": listing_data.get("price"),
            "Verdict": ai_data.get("verdict"),
            "Score": ai_data.get("score"),
            "Analysis": ai_data.get("analysis"),
            "URL": listing_data.get("url"),
            "STR_Metrics": str_metrics,
        }

        # Flatten STR metrics for CSV
        if str_metrics:
            result["Nightly_Rate"] = str_metrics.get("nightly_rate_estimate")
            result["Occupancy"] = str_metrics.get("occupancy_estimate")
            result["Gross_Revenue"] = str_metrics.get("gross_annual_revenue")
            result["NOI"] = str_metrics.get("noi")
            result["Cap_Rate"] = str_metrics.get("cap_rate")
            result["Monthly_Mortgage"] = str_metrics.get("monthly_mortgage")
            result["Monthly_Cash_Flow"] = str_metrics.get("monthly_cash_flow")
            result["Annual_Cash_Flow"] = str_metrics.get("annual_cash_flow")
            result["Cash_on_Cash"] = str_metrics.get("cash_on_cash_return")
            result["DSCR"] = str_metrics.get("dscr")
            result["Break_Even_Occupancy"] = str_metrics.get("break_even_occupancy")

        results.append(result)

    # Summary stats
    total = len(listings_db)
    evaluated_count = sum(1 for v in listings_db.values() if v.get("status") == "evaluated")
    unevaluated_count = sum(1 for v in listings_db.values() if v.get("status") == "unevaluated")
    print(f"\n📊 Database: {total} total, {evaluated_count} evaluated, {unevaluated_count} unevaluated")

    save_results(results, config)
    print("\n✅ All phases complete!")


def show_results(config_path="config.yaml"):
    """Display evaluated results without running the full pipeline."""
    config = load_config(config_path)
    listings_db = load_listings_db(config)

    # Build results from evaluated listings
    results = []
    for listing_key, listing_data in listings_db.items():
        if listing_data.get("status") != "evaluated":
            continue

        ai_data = listing_data.get("analysis", {})
        str_metrics = ai_data.get("str_metrics", {})

        result = {
            "Address": listing_data.get("address"),
            "Price": listing_data.get("price"),
            "Verdict": ai_data.get("verdict"),
            "Score": ai_data.get("score"),
            "Analysis": ai_data.get("analysis"),
            "URL": listing_data.get("url"),
            "STR_Metrics": str_metrics,
        }

        results.append(result)

    if not results:
        print("No evaluated listings found. Run the scraper first.")
        return

    # Print stats
    total = len(listings_db)
    evaluated = len(results)
    unevaluated = sum(1 for v in listings_db.values() if v.get("status") == "unevaluated")
    print(f"Database: {total} total, {evaluated} evaluated, {unevaluated} unevaluated\n")

    # Print the table
    print_results_table(results)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Analyze Zillow listings for investment opportunities")
    parser.add_argument(
        "-c", "--config",
        default="config.yaml",
        help="Path to configuration file (default: config.yaml)"
    )
    parser.add_argument(
        "--results",
        action="store_true",
        help="Show evaluated results table without running the scraper"
    )
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="Skip to Phase 3 (LLM analysis) - skip scraping and detail fetching"
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Reset all listings to unevaluated before running"
    )
    args = parser.parse_args()

    if args.results:
        show_results(config_path=args.config)
    else:
        main(config_path=args.config, skip_to_analysis=args.analyze, reset_all=args.reset)
