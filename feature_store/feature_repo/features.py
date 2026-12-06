"""Feast definitions: entity, source, feature view and feature service.

Ownership: Data/ML engineering (Muhammad Talha).
Source: data/customer_features.parquet, written by churn.feature_store.write_offline_source()
from the validated IBM Telco snapshot. Transformations: churn.features.engineer()
(avg_monthly_spend = total_charges / max(tenure, 1); num_services = count of subscribed services).
Event timestamps are CONSTRUCTED (the snapshot has none) and documented as simulated.
Freshness: a feature row is valid for 90 days (ttl); older values are treated as stale.
Excluded on purpose: customer_id as a feature, the churn label, and demographic attributes.
"""
from datetime import timedelta

from feast import Entity, FeatureService, FeatureView, Field, FileSource
from feast.types import Float64, Int64, String
from feast.value_type import ValueType

customer = Entity(name="customer", join_keys=["customer_id"], value_type=ValueType.STRING,
                  description="Telco customer (IBM sample customerID)")

customer_source = FileSource(
    name="customer_features_source",
    path="data/customer_features.parquet",
    timestamp_field="event_timestamp",
)

NUMERIC = [("tenure", Int64), ("monthly_charges", Float64), ("total_charges", Float64),
           ("avg_monthly_spend", Float64), ("num_services", Int64)]
CATEGORICAL = ["contract", "internet_service", "payment_method", "paperless_billing",
               "phone_service", "multiple_lines", "online_security", "online_backup",
               "device_protection", "tech_support", "streaming_tv", "streaming_movies"]

customer_features = FeatureView(
    name="customer_features",
    entities=[customer],
    ttl=timedelta(days=90),
    schema=[Field(name=n, dtype=t) for n, t in NUMERIC] + [Field(name=c, dtype=String) for c in CATEGORICAL],
    source=customer_source,
    online=True,
    tags={"owner": "ml-engineering", "version": "1"},
)

# A feature service pins the exact feature set a model version was trained on.
churn_model_v1 = FeatureService(name="churn_model_v1", features=[customer_features])
