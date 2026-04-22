"""
DailyNest Paid Campaign Manager
Reads YAML campaign configs and creates campaigns via Google Ads API
and Meta Marketing API, both set to PAUSED for review before launch.

Required environment variables:
  Google Ads:
    GOOGLE_ADS_DEVELOPER_TOKEN
    GOOGLE_ADS_CLIENT_ID
    GOOGLE_ADS_CLIENT_SECRET
    GOOGLE_ADS_REFRESH_TOKEN
    GOOGLE_ADS_CUSTOMER_ID        (format: 123-456-7890)
    GOOGLE_ADS_LOGIN_CUSTOMER_ID  (MCC account ID, if applicable)

  Meta:
    META_ACCESS_TOKEN             (System User token, not personal)
    META_AD_ACCOUNT_ID            (format: act_123456789)
    META_PIXEL_ID

Usage:
  python campaigns/campaign_manager.py --platform all
  python campaigns/campaign_manager.py --platform google
  python campaigns/campaign_manager.py --platform meta
  python campaigns/campaign_manager.py --status  # Print current campaign status
"""

import argparse
import os
import sys
import uuid
import yaml
from pathlib import Path

CAMPAIGNS_DIR = Path(__file__).parent
GOOGLE_CONFIG = CAMPAIGNS_DIR / "google_search_campaign.yaml"
META_CONFIG = CAMPAIGNS_DIR / "meta_campaign.yaml"


# ─────────────────────────────────────────────
# Config loading
# ─────────────────────────────────────────────

def load_config(path: Path) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        sys.exit(f"Missing required environment variable: {name}")
    return value


# ─────────────────────────────────────────────
# Google Ads
# ─────────────────────────────────────────────

def build_google_client():
    try:
        from google.ads.googleads.client import GoogleAdsClient
    except ImportError:
        sys.exit("google-ads SDK not installed. Run: pip install google-ads")

    credentials = {
        "developer_token": require_env("GOOGLE_ADS_DEVELOPER_TOKEN"),
        "client_id": require_env("GOOGLE_ADS_CLIENT_ID"),
        "client_secret": require_env("GOOGLE_ADS_CLIENT_SECRET"),
        "refresh_token": require_env("GOOGLE_ADS_REFRESH_TOKEN"),
        "use_proto_plus": True,
    }
    login_id = os.environ.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID")
    if login_id:
        credentials["login_customer_id"] = login_id.replace("-", "")

    return GoogleAdsClient.load_from_dict(credentials)


def create_google_campaign(client, customer_id: str, config: dict) -> str:
    """Create the campaign, budget, ad groups, keywords, and RSAs. Returns campaign resource name."""
    campaign_cfg = config["campaign"]
    ga_service = client.get_service("GoogleAdsService")
    campaign_service = client.get_service("CampaignService")
    budget_service = client.get_service("CampaignBudgetService")

    # 1. Create shared campaign budget
    budget_op = client.get_type("CampaignBudgetOperation")
    budget = budget_op.create
    budget.name = f"DailyNest Budget {uuid.uuid4().hex[:8]}"
    budget.delivery_method = client.enums.BudgetDeliveryMethodEnum.STANDARD
    budget.amount_micros = int(campaign_cfg["budget"]["daily_amount_usd"] * 1_000_000)

    budget_response = budget_service.mutate_campaign_budgets(
        customer_id=customer_id,
        operations=[budget_op],
    )
    budget_resource = budget_response.results[0].resource_name
    print(f"  [Google] Budget created: {budget_resource}")

    # 2. Create campaign
    campaign_op = client.get_type("CampaignOperation")
    campaign = campaign_op.create
    campaign.name = campaign_cfg["name"]
    campaign.status = client.enums.CampaignStatusEnum.PAUSED  # Always PAUSED
    campaign.advertising_channel_type = (
        client.enums.AdvertisingChannelTypeEnum.SEARCH
    )
    campaign.campaign_budget = budget_resource
    campaign.manual_cpc.enhanced_cpc_enabled = False

    # Network settings
    campaign.network_settings.target_google_search = True
    campaign.network_settings.target_search_network = False  # no search partners
    campaign.network_settings.target_content_network = False

    # Geo: United States
    geo_target_op = client.get_type("CampaignCriterionOperation")
    geo = geo_target_op.create
    geo.campaign = ""  # filled after campaign creation
    geo.location.geo_target_constant = "geoTargetConstants/2840"  # United States

    # Language: English
    lang_op = client.get_type("CampaignCriterionOperation")
    lang = lang_op.create
    lang.campaign = ""
    lang.language.language_constant = "languageConstants/1000"  # English

    # Ad schedule (Thu–Sun 8pm–midnight, Mon 6–8am)
    schedule_ops = _build_ad_schedule_ops(client, campaign_cfg.get("ad_schedule", []))

    campaign_response = campaign_service.mutate_campaigns(
        customer_id=customer_id,
        operations=[campaign_op],
    )
    campaign_resource = campaign_response.results[0].resource_name
    print(f"  [Google] Campaign created (PAUSED): {campaign_resource}")

    # Apply geo, language, and schedule criteria
    criterion_service = client.get_service("CampaignCriterionService")
    geo_op = client.get_type("CampaignCriterionOperation")
    geo_op.create.campaign = campaign_resource
    geo_op.create.location.geo_target_constant = "geoTargetConstants/2840"

    lang_op2 = client.get_type("CampaignCriterionOperation")
    lang_op2.create.campaign = campaign_resource
    lang_op2.create.language.language_constant = "languageConstants/1000"

    criteria_ops = [geo_op, lang_op2]
    for sched_op in schedule_ops:
        sched_op.create.campaign = campaign_resource
        criteria_ops.append(sched_op)

    criterion_service.mutate_campaign_criteria(
        customer_id=customer_id,
        operations=criteria_ops,
    )

    # 3. Campaign-level negative keywords
    _add_negative_keywords(client, customer_id, campaign_resource, config.get("negative_keywords", {}))

    # 4. Ad groups, keywords, and RSAs
    for ag_cfg in config.get("ad_groups", []):
        _create_ad_group(client, customer_id, campaign_resource, ag_cfg)

    print(f"  [Google] All ad groups created for campaign: {campaign_cfg['name']}")
    return campaign_resource


def _build_ad_schedule_ops(client, schedule_cfg: list) -> list:
    day_map = {
        "MONDAY": client.enums.DayOfWeekEnum.MONDAY,
        "TUESDAY": client.enums.DayOfWeekEnum.TUESDAY,
        "WEDNESDAY": client.enums.DayOfWeekEnum.WEDNESDAY,
        "THURSDAY": client.enums.DayOfWeekEnum.THURSDAY,
        "FRIDAY": client.enums.DayOfWeekEnum.FRIDAY,
        "SATURDAY": client.enums.DayOfWeekEnum.SATURDAY,
        "SUNDAY": client.enums.DayOfWeekEnum.SUNDAY,
    }
    minute_enum = client.enums.MinuteOfHourEnum.ZERO
    ops = []
    for window in schedule_cfg:
        for day_name in window["days"]:
            op = client.get_type("CampaignCriterionOperation")
            sched = op.create.ad_schedule
            sched.day_of_week = day_map[day_name]
            sched.start_hour = window["start_hour"] % 24
            sched.start_minute = minute_enum
            end_hour = window["end_hour"] % 24
            sched.end_hour = end_hour
            sched.end_minute = minute_enum
            ops.append(op)
    return ops


def _add_negative_keywords(client, customer_id: str, campaign_resource: str, neg_cfg: dict):
    criterion_service = client.get_service("CampaignCriterionService")
    ops = []
    for category, terms in neg_cfg.items():
        for term in terms:
            op = client.get_type("CampaignCriterionOperation")
            neg = op.create
            neg.campaign = campaign_resource
            neg.negative = True
            neg.keyword.text = term
            neg.keyword.match_type = client.enums.KeywordMatchTypeEnum.BROAD
            ops.append(op)

    if ops:
        criterion_service.mutate_campaign_criteria(
            customer_id=customer_id,
            operations=ops,
        )
        print(f"  [Google] Added {len(ops)} campaign-level negative keywords")


def _create_ad_group(client, customer_id: str, campaign_resource: str, ag_cfg: dict):
    ag_service = client.get_service("AdGroupService")
    ag_op = client.get_type("AdGroupOperation")
    ag = ag_op.create
    ag.name = ag_cfg["name"]
    ag.campaign = campaign_resource
    ag.status = client.enums.AdGroupStatusEnum.PAUSED
    ag.type_ = client.enums.AdGroupTypeEnum.SEARCH_STANDARD
    ag.cpc_bid_micros = int(ag_cfg["default_max_cpc_usd"] * 1_000_000)

    ag_response = ag_service.mutate_ad_groups(
        customer_id=customer_id,
        operations=[ag_op],
    )
    ag_resource = ag_response.results[0].resource_name
    print(f"    [Google] Ad group created (PAUSED): {ag_cfg['name']}")

    # Keywords
    _add_keywords(client, customer_id, ag_resource, ag_cfg.get("keywords", {}))

    # RSAs
    for ad_cfg in ag_cfg.get("ads", []):
        _create_rsa(client, customer_id, ag_resource, ad_cfg)


def _add_keywords(client, customer_id: str, ag_resource: str, kw_cfg: dict):
    kw_service = client.get_service("AdGroupCriterionService")
    ops = []

    phrase_kws = kw_cfg.get("phrase_match", [])
    exact_kws = kw_cfg.get("exact_match", [])

    # Strip bracket/quote wrappers from YAML representation
    def clean(text: str) -> str:
        return text.strip("[]\"'")

    for term in phrase_kws:
        op = client.get_type("AdGroupCriterionOperation")
        kw = op.create
        kw.ad_group = ag_resource
        kw.status = client.enums.AdGroupCriterionStatusEnum.ENABLED
        kw.keyword.text = clean(term)
        kw.keyword.match_type = client.enums.KeywordMatchTypeEnum.PHRASE
        ops.append(op)

    for term in exact_kws:
        op = client.get_type("AdGroupCriterionOperation")
        kw = op.create
        kw.ad_group = ag_resource
        kw.status = client.enums.AdGroupCriterionStatusEnum.ENABLED
        kw.keyword.text = clean(term)
        kw.keyword.match_type = client.enums.KeywordMatchTypeEnum.EXACT
        ops.append(op)

    if ops:
        kw_service.mutate_ad_group_criteria(
            customer_id=customer_id,
            operations=ops,
        )
        print(f"      [Google] Added {len(ops)} keywords")


def _create_rsa(client, customer_id: str, ag_resource: str, ad_cfg: dict):
    ad_service = client.get_service("AdGroupAdService")
    op = client.get_type("AdGroupAdOperation")
    ad_group_ad = op.create
    ad_group_ad.ad_group = ag_resource
    ad_group_ad.status = client.enums.AdGroupAdStatusEnum.PAUSED

    rsa = ad_group_ad.ad.responsive_search_ad
    rsa.final_urls.append(ad_cfg["final_url"])

    pin_map = {
        "POSITION_1": client.enums.ServedAssetFieldTypeEnum.HEADLINE_1,
        "POSITION_2": client.enums.ServedAssetFieldTypeEnum.HEADLINE_2,
        "POSITION_3": client.enums.ServedAssetFieldTypeEnum.HEADLINE_3,
        "UNSET": client.enums.ServedAssetFieldTypeEnum.UNSET,
    }

    for h in ad_cfg.get("headlines", []):
        asset = client.get_type("AdTextAsset")
        asset.text = h["text"]
        pin = h.get("pin", "UNSET")
        if pin != "UNSET":
            asset.pinned_field = pin_map.get(pin, client.enums.ServedAssetFieldTypeEnum.UNSET)
        rsa.headlines.append(asset)

    for d in ad_cfg.get("descriptions", []):
        asset = client.get_type("AdTextAsset")
        asset.text = d["text"]
        rsa.descriptions.append(asset)

    ad_service.mutate_ad_group_ads(
        customer_id=customer_id,
        operations=[op],
    )
    print(f"      [Google] RSA created (PAUSED)")


def run_google(config: dict):
    print("\n=== Google Ads: Creating campaign ===")
    client = build_google_client()
    raw_id = require_env("GOOGLE_ADS_CUSTOMER_ID").replace("-", "")
    resource = create_google_campaign(client, raw_id, config)
    print(f"\n[Google] Done. Campaign resource: {resource}")
    print("[Google] Status: PAUSED — review in Google Ads UI before enabling.\n")


# ─────────────────────────────────────────────
# Meta Marketing API
# ─────────────────────────────────────────────

def build_meta_client():
    try:
        from facebook_business.api import FacebookAdsApi
        from facebook_business.adobjects.adaccount import AdAccount
    except ImportError:
        sys.exit("facebook-business SDK not installed. Run: pip install facebook-business")

    access_token = require_env("META_ACCESS_TOKEN")
    FacebookAdsApi.init(access_token=access_token)
    ad_account_id = require_env("META_AD_ACCOUNT_ID")  # format: act_123456789
    return AdAccount(ad_account_id)


def create_meta_campaign(account, config: dict) -> str:
    from facebook_business.adobjects.campaign import Campaign

    camp_cfg = config["campaign"]

    params = {
        "name": camp_cfg["name"],
        "objective": "OUTCOME_LEADS",
        "status": Campaign.Status.paused,  # Always PAUSED
        "special_ad_categories": [],
    }
    campaign = account.create_campaign(params=params)
    campaign_id = campaign["id"]
    print(f"  [Meta] Campaign created (PAUSED): {camp_cfg['name']} (ID: {campaign_id})")

    for ad_set_cfg in config.get("ad_sets", []):
        ad_set_id = _create_meta_ad_set(account, campaign_id, ad_set_cfg)
        for ad_cfg in ad_set_cfg.get("ads", []):
            _create_meta_ad(account, ad_set_id, ad_cfg)

    # Story ads (attached to first ad set if present)
    story_ads = config.get("story_ads", [])
    if story_ads and config.get("ad_sets"):
        first_ad_set_id = _get_first_ad_set_id(account, campaign_id)
        if first_ad_set_id:
            for story_cfg in story_ads:
                _create_meta_ad(account, first_ad_set_id, story_cfg)

    return campaign_id


def _create_meta_ad_set(account, campaign_id: str, cfg: dict) -> str:
    from facebook_business.adobjects.adset import AdSet

    pixel_id = require_env("META_PIXEL_ID")

    targeting = _build_meta_targeting(cfg.get("targeting", {}))

    params = {
        "name": cfg["name"],
        "campaign_id": campaign_id,
        "status": AdSet.Status.paused,
        "daily_budget": int(cfg["daily_budget_usd"] * 100),  # cents
        "billing_event": AdSet.BillingEvent.impressions,
        "optimization_goal": AdSet.OptimizationGoal.lead_generation,
        "bid_strategy": AdSet.BidStrategy.lowest_cost_without_cap,
        "targeting": targeting,
        "promoted_object": {
            "pixel_id": pixel_id,
            "custom_event_type": "LEAD",
        },
    }

    ad_set = account.create_ad_set(params=params)
    ad_set_id = ad_set["id"]
    print(f"    [Meta] Ad set created (PAUSED): {cfg['name']} (ID: {ad_set_id})")
    return ad_set_id


def _build_meta_targeting(targeting_cfg: dict) -> dict:
    targeting = {
        "age_min": targeting_cfg.get("age_min", 32),
        "age_max": targeting_cfg.get("age_max", 45),
        "genders": [2],  # 1=male, 2=female
        "geo_locations": {"countries": ["US"]},
        "device_platforms": ["mobile", "desktop"],
        "publisher_platforms": ["instagram", "facebook"],
        "instagram_positions": ["stream", "story", "reels"],
        "facebook_positions": ["feed", "story"],
        "audience_network_positions": [],  # Excluded intentionally
    }

    # Flatten interests from high_confidence and medium_confidence buckets
    all_interests = []
    interest_cfg = targeting_cfg.get("interests", {})
    if isinstance(interest_cfg, dict):
        for bucket in interest_cfg.values():
            all_interests.extend(bucket)
    elif isinstance(interest_cfg, list):
        all_interests = interest_cfg

    if all_interests:
        # Meta requires interest IDs; names are used here as placeholders.
        # Before launch: use the Targeting Search API or Ads Manager to resolve
        # each name to its numeric ID and replace these entries.
        targeting["interests"] = [{"name": i} for i in all_interests]

    behaviors_cfg = targeting_cfg.get("behaviors", [])
    if behaviors_cfg:
        targeting["behaviors"] = [{"name": b} for b in behaviors_cfg]

    return targeting


def _create_meta_ad(account, ad_set_id: str, ad_cfg: dict):
    from facebook_business.adobjects.adcreative import AdCreative
    from facebook_business.adobjects.ad import Ad

    copy = ad_cfg.get("copy", {})
    page_id = os.environ.get("META_PAGE_ID", "")

    creative_params = {
        "name": f"Creative — {ad_cfg['name']}",
        "object_story_spec": {
            "page_id": page_id,
            "link_data": {
                "message": copy.get("primary_text", ""),
                "name": copy.get("headline", ""),
                "description": copy.get("link_description", ""),
                "link": copy.get("destination_url", "https://dailynest.io/try"),
                "call_to_action": {
                    "type": copy.get("call_to_action", "SIGN_UP"),
                },
            },
        },
    }

    creative = account.create_ad_creative(params=creative_params)
    creative_id = creative["id"]

    ad_params = {
        "name": ad_cfg["name"],
        "adset_id": ad_set_id,
        "creative": {"creative_id": creative_id},
        "status": Ad.Status.paused,
    }
    ad = account.create_ad(params=ad_params)
    print(f"      [Meta] Ad created (PAUSED): {ad_cfg['name']} (ID: {ad['id']})")


def _get_first_ad_set_id(account, campaign_id: str) -> str | None:
    from facebook_business.adobjects.adset import AdSet
    ad_sets = account.get_ad_sets(
        fields=["id"],
        params={"campaign_id": campaign_id, "limit": 1},
    )
    return ad_sets[0]["id"] if ad_sets else None


def run_meta(config: dict):
    print("\n=== Meta: Creating campaign ===")
    account = build_meta_client()
    campaign_id = create_meta_campaign(account, config)
    print(f"\n[Meta] Done. Campaign ID: {campaign_id}")
    print("[Meta] Status: PAUSED — review in Meta Ads Manager before enabling.\n")


# ─────────────────────────────────────────────
# Status check
# ─────────────────────────────────────────────

def print_status():
    print("\n=== Campaign Configuration Summary ===\n")

    g = load_config(GOOGLE_CONFIG)
    gc = g["campaign"]
    print(f"GOOGLE SEARCH")
    print(f"  Campaign : {gc['name']}")
    print(f"  Status   : {gc['status']}")
    print(f"  Budget   : ${gc['budget']['daily_amount_usd']}/day")
    print(f"  Ad groups: {len(g.get('ad_groups', []))}")
    for ag in g.get("ad_groups", []):
        kw_count = len(ag.get("keywords", {}).get("phrase_match", [])) + \
                   len(ag.get("keywords", {}).get("exact_match", []))
        print(f"    • {ag['name']} — {kw_count} keywords, max CPC ${ag['default_max_cpc_usd']}")

    print()

    m = load_config(META_CONFIG)
    mc = m["campaign"]
    print(f"META (Instagram + Facebook)")
    print(f"  Campaign : {mc['name']}")
    print(f"  Status   : {mc['status']}")
    print(f"  Ad sets  : {len(m.get('ad_sets', []))}")
    for ads in m.get("ad_sets", []):
        ad_count = len(ads.get("ads", []))
        print(f"    • {ads['name']} — ${ads['daily_budget_usd']}/day, {ad_count} ads")

    total_daily = gc["budget"]["daily_amount_usd"] + \
                  sum(a["daily_budget_usd"] for a in m.get("ad_sets", []))
    print(f"\n  Total daily budget : ${total_daily:.2f}")
    print(f"  Total monthly est. : ${total_daily * 30:.0f}")
    google_pct = gc["budget"]["daily_amount_usd"] / total_daily * 100
    meta_pct = 100 - google_pct
    print(f"  Split              : Google {google_pct:.0f}% / Meta {meta_pct:.0f}%\n")


# ─────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="DailyNest campaign manager")
    parser.add_argument(
        "--platform",
        choices=["google", "meta", "all"],
        default="all",
        help="Which platform to create campaigns on (default: all)",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Print campaign configuration summary without creating anything",
    )
    args = parser.parse_args()

    if args.status:
        print_status()
        return

    google_config = load_config(GOOGLE_CONFIG)
    meta_config = load_config(META_CONFIG)

    if args.platform in ("google", "all"):
        run_google(google_config)

    if args.platform in ("meta", "all"):
        run_meta(meta_config)

    print("=" * 50)
    print("Both campaigns created as PAUSED.")
    print("Review in Google Ads and Meta Ads Manager before enabling.")
    print("=" * 50)


if __name__ == "__main__":
    main()
