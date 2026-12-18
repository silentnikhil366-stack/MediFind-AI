"""ML Stock-Out Prediction using Pandas and Scikit-learn with transparent fallback."""

from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error

from database.db import fetch_all, transaction

MIN_DAYS_FOR_ML = 7
MIN_UNITS_FOR_ML = 10


def _build_daily_series(sales_rows: list[dict[str, Any]], end_date: date) -> pd.DataFrame:
    """Create a continuous daily demand DataFrame from the first sale date to end_date."""
    if not sales_rows:
        return pd.DataFrame(columns=["sale_date", "quantity_sold", "day_idx", "day_of_week"])

    df = pd.DataFrame(sales_rows)
    df["sale_date"] = pd.to_datetime(df["sale_date"]).dt.date
    grouped = df.groupby("sale_date", as_index=False)["quantity_sold"].sum()

    start_date = grouped["sale_date"].min()
    full_range = pd.date_range(start=start_date, end=end_date, freq="D").date
    cal_df = pd.DataFrame({"sale_date": full_range})
    merged = cal_df.merge(grouped, on="sale_date", how="left").fillna({"quantity_sold": 0})
    merged["quantity_sold"] = merged["quantity_sold"].astype(float)
    merged["day_idx"] = np.arange(len(merged), dtype=float)
    merged["day_of_week"] = pd.to_datetime(merged["sale_date"]).dt.day_of_week.astype(float)
    return merged


def predict_medicine_stockout(
    inventory_row: dict[str, Any],
    sales_rows: list[dict[str, Any]],
    horizon_days: int = 14,
    reference_date: Optional[date] = None,
) -> dict[str, Any]:
    """Predict future demand and estimated stock-out date for one inventory item."""
    ref_day = reference_date or date.today()
    current_stock = int(inventory_row.get("quantity", 0))
    min_stock = int(inventory_row.get("min_stock_level", 10))
    distinct_sale_days = len({row["sale_date"] for row in sales_rows})
    total_units_sold = sum(int(row["quantity_sold"]) for row in sales_rows)

    daily_df = _build_daily_series(sales_rows, ref_day)
    future_dates = [ref_day + timedelta(days=i + 1) for i in range(horizon_days)]

    if distinct_sale_days >= MIN_DAYS_FOR_ML and total_units_sold >= MIN_UNITS_FOR_ML and len(daily_df) >= MIN_DAYS_FOR_ML:
        # Chronological split: train on earlier days, evaluate MAE on last max(2, 20%) days
        split_idx = max(4, int(len(daily_df) * 0.8))
        feature_cols = ["day_idx", "day_of_week"]

        X_train = daily_df.iloc[:split_idx][feature_cols]
        y_train = daily_df.iloc[:split_idx]["quantity_sold"]
        X_val = daily_df.iloc[split_idx:][feature_cols]
        y_val = daily_df.iloc[split_idx:]["quantity_sold"]

        val_model = Ridge(alpha=1.0)
        val_model.fit(X_train, y_train)
        val_mae = round(float(mean_absolute_error(y_val, np.clip(val_model.predict(X_val), 0.0, None))), 2) if len(X_val) > 0 else 0.0

        # Fit final forecasting model on full observed series
        model = Ridge(alpha=1.0)
        model.fit(daily_df[feature_cols], daily_df["quantity_sold"])

        last_idx = float(daily_df["day_idx"].iloc[-1])
        future_X = pd.DataFrame({
            "day_idx": [last_idx + i + 1 for i in range(horizon_days)],
            "day_of_week": [float(d.weekday()) for d in future_dates],
        })
        raw_preds = np.clip(model.predict(future_X), 0.1, None)
        # Blend lightly with recent 7-day mean to keep forecasts stable on short hackathon series
        recent_avg = float(daily_df["quantity_sold"].tail(7).mean())
        predicted_daily = np.round(0.75 * raw_preds + 0.25 * max(recent_avg, 0.1), 2)

        avg_daily_sales = round(float(daily_df["quantity_sold"].mean()), 2)
        method_label = "Scikit-learn Ridge Demand Model"
        is_demo_estimate = False
        notes = f"Trained on {len(daily_df)} calendar days ({distinct_sale_days} active sale days, validation MAE: {val_mae} units/day)."
    else:
        # Transparent baseline fallback — never claim an untrained model is ML
        if total_units_sold > 0 and len(daily_df) > 0:
            avg_daily_sales = round(max(float(total_units_sold) / max(len(daily_df), 1), 0.5), 2)
            notes = (
                f"DEMO ESTIMATE (Baseline Fallback): Only {distinct_sale_days} sale day(s) / {total_units_sold} unit(s) recorded "
                f"(need >= {MIN_DAYS_FOR_ML} sale days & >= {MIN_UNITS_FOR_ML} units to train Scikit-learn)."
            )
        else:
            avg_daily_sales = round(max(1.0, min_stock * 0.15), 2)
            notes = "DEMO ESTIMATE (Baseline Fallback): No historical sales yet; using 15% of minimum stock level per day baseline."
        predicted_daily = np.full(horizon_days, avg_daily_sales, dtype=float)
        method_label = "DEMO ESTIMATE (Baseline Fallback)"
        is_demo_estimate = True
        val_mae = None

    predicted_7d = round(float(predicted_daily[:7].sum()), 1)
    predicted_14d = round(float(predicted_daily[:14].sum()), 1)
    forecast_daily_rate = max(float(predicted_daily.mean()), 0.1)
    horizon_total = round(float(predicted_daily.sum()), 1)

    if current_stock == 0:
        days_left = 0.0
    else:
        days_left = round(current_stock / forecast_daily_rate, 1)

    est_stockout_date = (ref_day + timedelta(days=int(round(days_left)))).strftime("%Y-%m-%d")

    if current_stock <= 0 or days_left <= 3 or current_stock <= min_stock * 0.5:
        risk_level = "Critical"
    elif days_left <= 7 or current_stock <= min_stock:
        risk_level = "High"
    elif days_left <= 14:
        risk_level = "Moderate"
    else:
        risk_level = "Low"

    # Recommended purchase quantity covers forecast horizon + safety stock minus current stock
    target_stock = horizon_total + min_stock
    recommended_purchase_qty = max(0, int(np.ceil(target_stock - current_stock)))

    # Seasonal & weekday pattern analysis
    cat_lower = str(inventory_row.get("category") or "").lower()
    med_lower = str(inventory_row.get("medicine_name") or "").lower()
    peak_dow_name = "Steady"
    if len(daily_df) >= 7 and total_units_sold > 0:
        dow_means = daily_df.groupby("day_of_week")["quantity_sold"].mean()
        peak_dow = int(dow_means.idxmax())
        dow_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        peak_dow_name = dow_names[peak_dow % 7]

    if any(k in cat_lower or k in med_lower for k in ("antipyretic", "cough", "cold", "respiratory", "paracetamol", "cetirizine", "dextro", "salbutamol")):
        seasonal_tag = "Monsoon & Winter Peak"
        seasonal_insight = f"High respiratory/fever seasonality; weekly peak observed on {peak_dow_name}."
    elif any(k in cat_lower or k in med_lower for k in ("hydration", "ors", "electrolyte")):
        seasonal_tag = "Summer Hydration Surge"
        seasonal_insight = f"Warm-weather dehydration demand pattern; weekly peak on {peak_dow_name}."
    elif any(k in cat_lower or k in med_lower for k in ("diabetes", "cardiac", "metformin", "atorvastatin")):
        seasonal_tag = "Year-Round Chronic Refill"
        seasonal_insight = f"Steady monthly prescription refill demand; peak day: {peak_dow_name}."
    else:
        seasonal_tag = "Standard Seasonal Baseline"
        seasonal_insight = f"Baseline dispensing velocity; highest observed demand day: {peak_dow_name}."

    forecast_series = [
        {"date": d.strftime("%Y-%m-%d"), "predicted_demand": round(float(val), 2)}
        for d, val in zip(future_dates, predicted_daily)
    ]
    history_series = [
        {"date": row["sale_date"].strftime("%Y-%m-%d"), "actual_sales": float(row["quantity_sold"])}
        for _, row in daily_df.iterrows()
    ]

    return {
        "inventory_id": inventory_row["inventory_id"],
        "medicine_id": inventory_row["medicine_id"],
        "medicine_name": f"{inventory_row['medicine_name']} ({inventory_row['strength']} {inventory_row['dosage_form']})",
        "category": inventory_row.get("category", "General"),
        "current_stock": current_stock,
        "min_stock_level": min_stock,
        "avg_daily_sales": avg_daily_sales,
        "predicted_7d_demand": predicted_7d,
        "predicted_14d_demand": predicted_14d,
        "days_until_stockout": days_left,
        "estimated_stockout_date": est_stockout_date,
        "risk_level": risk_level,
        "recommended_purchase_qty": recommended_purchase_qty,
        "seasonal_demand_tag": seasonal_tag,
        "seasonal_insight": seasonal_insight,
        "model_method": method_label,
        "is_demo_estimate": is_demo_estimate,
        "validation_mae": val_mae,
        "explanation": notes,
        "history_series": history_series,
        "forecast_series": forecast_series,
    }


def predict_pharmacy_stockouts(
    pharmacy_id: int,
    horizon_days: int = 14,
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """Run stock-out predictions across every inventory SKU of a pharmacy."""
    inventory_rows = fetch_all(
        """
        SELECT
            i.inventory_id,
            i.pharmacy_id,
            i.medicine_id,
            i.quantity,
            i.min_stock_level,
            i.price,
            i.expiry_date,
            m.name AS medicine_name,
            m.strength,
            m.dosage_form,
            m.category
        FROM Inventory i
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        WHERE i.pharmacy_id = ?
        ORDER BY m.name ASC, m.strength ASC
        """,
        (pharmacy_id,),
        db_path=db_path,
    )

    sales_all = fetch_all(
        """
        SELECT medicine_id, sale_date, quantity_sold
        FROM Sales
        WHERE pharmacy_id = ?
        ORDER BY sale_date ASC
        """,
        (pharmacy_id,),
        db_path=db_path,
    )

    sales_by_med: dict[int, list[dict[str, Any]]] = {}
    for s in sales_all:
        sales_by_med.setdefault(int(s["medicine_id"]), []).append(s)

    predictions = [
        predict_medicine_stockout(inv, sales_by_med.get(int(inv["medicine_id"]), []), horizon_days=horizon_days)
        for inv in inventory_rows
    ]
    risk_order = {"Critical": 0, "High": 1, "Moderate": 2, "Low": 3}
    predictions.sort(key=lambda p: (risk_order.get(p["risk_level"], 9), p["days_until_stockout"]))
    if predictions:
        save_stock_predictions(pharmacy_id, predictions, db_path=db_path)
    return predictions


def save_stock_predictions(
    pharmacy_id: int,
    predictions: list[dict[str, Any]],
    db_path: Optional[str | Path] = None,
) -> int:
    """Persist computed AI stock prediction snapshots into AI_Stock_Predictions."""
    saved = 0
    with transaction(db_path) as conn:
        for p in predictions:
            inv_id = int(p["inventory_id"])
            existing = conn.execute(
                "SELECT prediction_id FROM AI_Stock_Predictions WHERE inventory_id = ?",
                (inv_id,),
            ).fetchone()
            params = (
                int(pharmacy_id),
                int(p["medicine_id"]),
                str(p["medicine_name"]),
                str(p.get("category") or "General"),
                int(p["current_stock"]),
                int(p["min_stock_level"]),
                float(p["avg_daily_sales"]),
                float(p["predicted_7d_demand"]),
                float(p["predicted_14d_demand"]),
                float(p["days_until_stockout"]),
                str(p["estimated_stockout_date"]),
                str(p["risk_level"]),
                int(p["recommended_purchase_qty"]),
                str(p.get("seasonal_demand_tag") or ""),
                str(p.get("seasonal_insight") or ""),
                str(p["model_method"]),
                1 if p.get("is_demo_estimate") else 0,
                str(p.get("explanation") or ""),
            )
            if existing is not None:
                conn.execute(
                    """
                    UPDATE AI_Stock_Predictions
                    SET pharmacy_id = ?, medicine_id = ?, medicine_name = ?, category = ?,
                        current_stock = ?, min_stock_level = ?, avg_daily_sales = ?,
                        predicted_7d_demand = ?, predicted_14d_demand = ?, days_until_stockout = ?,
                        estimated_stockout_date = ?, risk_level = ?, recommended_purchase_qty = ?,
                        seasonal_demand_tag = ?, seasonal_insight = ?, model_method = ?,
                        is_demo_estimate = ?, explanation = ?, generated_at = datetime('now', 'localtime')
                    WHERE inventory_id = ?
                    """,
                    (*params, inv_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO AI_Stock_Predictions (
                        pharmacy_id, medicine_id, medicine_name, category,
                        current_stock, min_stock_level, avg_daily_sales,
                        predicted_7d_demand, predicted_14d_demand, days_until_stockout,
                        estimated_stockout_date, risk_level, recommended_purchase_qty,
                        seasonal_demand_tag, seasonal_insight, model_method,
                        is_demo_estimate, explanation, inventory_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (*params, inv_id),
                )
            saved += 1
    return saved


def get_stored_stock_predictions(
    pharmacy_id: int,
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """Retrieve persisted AI stock prediction records from database for a pharmacy."""
    return fetch_all(
        """
        SELECT *
        FROM AI_Stock_Predictions
        WHERE pharmacy_id = ?
        ORDER BY days_until_stockout ASC, medicine_name ASC
        """,
        (pharmacy_id,),
        db_path=db_path,
    )
