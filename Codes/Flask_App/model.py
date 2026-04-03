from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import yfinance as yf
from yfinance.exceptions import YFRateLimitError


class StockAnalysisError(Exception):
    """Custom exception for predictable stock analysis failures."""


@dataclass
class RegressionArtifacts:
    model: Any
    scaler: Any
    x_test: np.ndarray
    y_test: np.ndarray
    y_pred_test: np.ndarray
    test_dates: pd.Index


class SimpleStandardScaler:
    """Small replacement for sklearn StandardScaler to avoid heavy dependency."""

    def __init__(self):
        self.mean_: np.ndarray | None = None
        self.scale_: np.ndarray | None = None

    def fit(self, x: np.ndarray):
        self.mean_ = np.mean(x, axis=0)
        std = np.std(x, axis=0)
        self.scale_ = np.where(std == 0, 1.0, std)
        return self

    def transform(self, x: np.ndarray) -> np.ndarray:
        if self.mean_ is None or self.scale_ is None:
            raise StockAnalysisError("Scaler has not been fitted.")
        return (x - self.mean_) / self.scale_

    def fit_transform(self, x: np.ndarray) -> np.ndarray:
        return self.fit(x).transform(x)


class SimpleLinearRegression:
    """Ordinary least squares linear regression with intercept."""

    def __init__(self):
        self.coef_: np.ndarray | None = None
        self.intercept_: float | None = None

    def fit(self, x: np.ndarray, y: np.ndarray):
        x_augmented = np.column_stack([np.ones((x.shape[0], 1)), x])
        beta, *_ = np.linalg.lstsq(x_augmented, y, rcond=None)
        self.intercept_ = float(beta[0])
        self.coef_ = beta[1:]
        return self

    def predict(self, x: np.ndarray) -> np.ndarray:
        if self.coef_ is None or self.intercept_ is None:
            raise StockAnalysisError("Model has not been trained.")
        return x @ self.coef_ + self.intercept_


def mean_squared_error(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    diff = y_true - y_pred
    return float(np.mean(diff * diff))


def r2_score(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    if ss_tot == 0:
        return 0.0
    return 1.0 - (ss_res / ss_tot)


def _load_local_fallback_data(ticker: str) -> pd.DataFrame | None:
    """Load bundled preprocessed data for known symbols when live API is unavailable."""
    normalized = ticker.upper().replace(".NS", "")
    dataset_path = (
        Path(__file__).resolve().parents[1]
        / "Historical_Data_Analysis"
        / "Preprocessed_Dataset"
        / f"Preprocessed_{normalized}_Dataset.csv"
    )

    if not dataset_path.exists():
        return None

    data = pd.read_csv(dataset_path)
    if data.empty:
        return None

    data.columns = [str(col).strip().capitalize() for col in data.columns]
    required_cols = ["Date", "Open", "High", "Low", "Close", "Volume"]
    if any(col not in data.columns for col in required_cols):
        return None

    data["Date"] = pd.to_datetime(data["Date"], errors="coerce")
    data = data.dropna(subset=["Date"]).set_index("Date").sort_index()
    data = data[["Open", "High", "Low", "Close", "Volume"]].copy()
    data = data.ffill().bfill()
    data["MA50"] = data["Close"].rolling(window=50).mean()
    data["MA100"] = data["Close"].rolling(window=100).mean()

    return data


def fetch_stock_data(ticker: str, period: str = "5y") -> pd.DataFrame:
    """Fetch historical OHLCV stock data from Yahoo Finance."""
    if not ticker:
        raise StockAnalysisError("Ticker cannot be empty.")

    rate_limited = False

    try:
        # Primary request path.
        data = yf.download(ticker, period=period, interval="1d", progress=False)
    except YFRateLimitError:
        data = pd.DataFrame()
        rate_limited = True

    # If no data, try the alternate history endpoint. This helps distinguish
    # invalid symbols from temporary Yahoo API throttling.
    if data is None or data.empty:
        try:
            data = yf.Ticker(ticker).history(period=period, interval="1d")
        except YFRateLimitError as exc:
            data = pd.DataFrame()
            rate_limited = True

    if data is None or data.empty:
        local_data = _load_local_fallback_data(ticker)
        if local_data is not None:
            return local_data

    if data is None or data.empty:
        if rate_limited:
            raise StockAnalysisError(
                "Yahoo Finance is rate limiting requests right now and no local dataset "
                "exists for this ticker. Please wait a minute and try again."
            )

    if data is None or data.empty:
        raise StockAnalysisError(
            "Stock not found or no data available for this ticker. "
            "Try symbols like AAPL, MSFT, TCS.NS, or RELIANCE.NS."
        )

    if isinstance(data.columns, pd.MultiIndex):
        data.columns = [col[0] for col in data.columns]

    required_cols = ["Open", "High", "Low", "Close", "Volume"]
    missing_cols = [col for col in required_cols if col not in data.columns]
    if missing_cols:
        raise StockAnalysisError(
            f"Data source did not return expected columns: {', '.join(missing_cols)}"
        )

    data = data[required_cols].copy()
    data = data.ffill().bfill()
    data["MA50"] = data["Close"].rolling(window=50).mean()
    data["MA100"] = data["Close"].rolling(window=100).mean()

    return data


def preprocess_data(data: pd.DataFrame, lags: int = 7):
    """Create lag-based features and labels for regression."""
    if len(data) < 180:
        raise StockAnalysisError(
            "Not enough historical data to train the model. Try another ticker."
        )

    close_series = data["Close"].copy().ffill().bfill()

    model_frame = pd.DataFrame({"Close": close_series})
    for i in range(1, lags + 1):
        model_frame[f"lag_{i}"] = model_frame["Close"].shift(i)

    model_frame = model_frame.dropna()

    if len(model_frame) < 100:
        raise StockAnalysisError("Not enough processed samples to train this model.")

    feature_columns = [f"lag_{i}" for i in range(1, lags + 1)]
    x = model_frame[feature_columns].values
    y = model_frame["Close"].values
    dates = model_frame.index

    return x, y, dates, close_series


def train_regression_model(x: np.ndarray, y: np.ndarray, dates: pd.Index) -> RegressionArtifacts:
    """Split data, scale features, train model, and generate test predictions."""
    split_index = int(len(x) * 0.8)
    if split_index < 20:
        raise StockAnalysisError("Dataset split is too small. Try another ticker.")

    x_train, x_test = x[:split_index], x[split_index:]
    y_train, y_test = y[:split_index], y[split_index:]
    test_dates = dates[split_index:]

    scaler = SimpleStandardScaler()
    x_train_scaled = scaler.fit_transform(x_train)
    x_test_scaled = scaler.transform(x_test)

    model = SimpleLinearRegression()
    model.fit(x_train_scaled, y_train)
    y_pred_test = model.predict(x_test_scaled)

    return RegressionArtifacts(
        model=model,
        scaler=scaler,
        x_test=x_test,
        y_test=y_test,
        y_pred_test=y_pred_test,
        test_dates=test_dates,
    )


def predict_future_prices(
    model: SimpleLinearRegression,
    scaler: SimpleStandardScaler,
    close_series: pd.Series,
    prediction_days: int,
    lags: int = 7,
):
    """Predict future prices iteratively using previous closes and predictions."""
    recent_closes = close_series.tolist()
    if len(recent_closes) < lags:
        raise StockAnalysisError("Not enough recent values to create future predictions.")

    future_predictions = []
    for _ in range(prediction_days):
        features = np.array([recent_closes[-i] for i in range(1, lags + 1)]).reshape(1, -1)
        scaled_features = scaler.transform(features)
        next_price = float(model.predict(scaled_features)[0])
        future_predictions.append(next_price)
        recent_closes.append(next_price)

    last_date = close_series.index[-1]
    future_dates = pd.bdate_range(start=last_date + pd.Timedelta(days=1), periods=prediction_days)

    return future_dates, future_predictions


def create_price_chart(data: pd.DataFrame, ticker: str) -> str:
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=data.index, y=data["Close"], mode="lines", name="Close"))
    fig.add_trace(go.Scatter(x=data.index, y=data["MA50"], mode="lines", name="MA 50"))
    fig.add_trace(go.Scatter(x=data.index, y=data["MA100"], mode="lines", name="MA 100"))

    fig.update_layout(
        title=f"{ticker} Price and Moving Averages",
        xaxis_title="Date",
        yaxis_title="Price",
        template="plotly_white",
        margin=dict(l=20, r=20, t=55, b=30),
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def create_actual_vs_predicted_chart(test_dates: pd.Index, y_test: np.ndarray, y_pred_test: np.ndarray) -> str:
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=test_dates, y=y_test, mode="lines", name="Actual"))
    fig.add_trace(go.Scatter(x=test_dates, y=y_pred_test, mode="lines", name="Predicted"))

    fig.update_layout(
        title="Predicted vs Actual (Test Data)",
        xaxis_title="Date",
        yaxis_title="Close Price",
        template="plotly_white",
        margin=dict(l=20, r=20, t=55, b=30),
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def create_future_chart(close_series: pd.Series, future_dates: pd.Index, future_predictions: list[float]) -> str:
    recent_history = close_series.tail(120)
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=recent_history.index,
            y=recent_history.values,
            mode="lines",
            name="Recent Close",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=future_dates,
            y=future_predictions,
            mode="lines+markers",
            name="Future Forecast",
            line=dict(dash="dot"),
        )
    )

    fig.update_layout(
        title="Future Trend Forecast",
        xaxis_title="Date",
        yaxis_title="Close Price",
        template="plotly_white",
        margin=dict(l=20, r=20, t=55, b=30),
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def build_comparison_chart(symbols: list[str], period: str = "1y") -> str:
    if len(symbols) < 2:
        raise StockAnalysisError("Please provide at least two tickers for comparison.")

    fig = go.Figure()
    valid_count = 0
    rate_limited = False

    for symbol in symbols[:5]:
        try:
            data = yf.download(symbol, period=period, interval="1d", progress=False)
        except YFRateLimitError:
            data = pd.DataFrame()
            rate_limited = True

        if data is None or data.empty:
            try:
                data = yf.Ticker(symbol).history(period=period, interval="1d")
            except YFRateLimitError:
                data = pd.DataFrame()
                rate_limited = True

        if data is None or data.empty:
            local_data = _load_local_fallback_data(symbol)
            if local_data is not None:
                data = local_data.tail(252)

        if data is None or data.empty or "Close" not in data.columns:
            continue
        norm_close = (data["Close"] / data["Close"].iloc[0]) * 100
        fig.add_trace(go.Scatter(x=data.index, y=norm_close, mode="lines", name=symbol))
        valid_count += 1

    if valid_count < 2:
        if rate_limited:
            raise StockAnalysisError(
                "Yahoo Finance is rate limiting comparison requests and local data was "
                "not available for enough tickers."
            )
        raise StockAnalysisError(
            "Unable to build comparison chart. Check ticker symbols and try again."
        )

    fig.update_layout(
        title="Multi-Stock Comparison (Normalized to 100)",
        xaxis_title="Date",
        yaxis_title="Normalized Price",
        template="plotly_white",
        margin=dict(l=20, r=20, t=55, b=30),
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def analyze_stock(ticker: str, prediction_days: int = 7) -> dict:
    data = fetch_stock_data(ticker=ticker)
    x, y, dates, close_series = preprocess_data(data=data)
    artifacts = train_regression_model(x=x, y=y, dates=dates)

    rmse = float(np.sqrt(mean_squared_error(artifacts.y_test, artifacts.y_pred_test)))
    r2 = float(r2_score(artifacts.y_test, artifacts.y_pred_test))

    future_dates, future_predictions = predict_future_prices(
        model=artifacts.model,
        scaler=artifacts.scaler,
        close_series=close_series,
        prediction_days=prediction_days,
    )

    latest_close = float(close_series.iloc[-1])
    final_prediction = float(future_predictions[-1])
    trend = "Up" if final_prediction >= latest_close else "Down"

    latest_row = data.tail(1).copy().fillna(0)
    latest_data = {
        "date": latest_row.index[0].strftime("%Y-%m-%d"),
        "open": float(latest_row["Open"].iloc[0]),
        "high": float(latest_row["High"].iloc[0]),
        "low": float(latest_row["Low"].iloc[0]),
        "close": float(latest_row["Close"].iloc[0]),
        "volume": int(latest_row["Volume"].iloc[0]),
        "ma50": float(latest_row["MA50"].iloc[0]) if latest_row["MA50"].iloc[0] else 0.0,
        "ma100": float(latest_row["MA100"].iloc[0]) if latest_row["MA100"].iloc[0] else 0.0,
    }

    return {
        "ticker": ticker,
        "latest_data": latest_data,
        "rmse": rmse,
        "r2": r2,
        "trend": trend,
        "prediction_days": prediction_days,
        "last_predicted_price": final_prediction,
        "price_chart": create_price_chart(data=data, ticker=ticker),
        "actual_vs_pred_chart": create_actual_vs_predicted_chart(
            test_dates=artifacts.test_dates,
            y_test=artifacts.y_test,
            y_pred_test=artifacts.y_pred_test,
        ),
        "future_chart": create_future_chart(
            close_series=close_series,
            future_dates=future_dates,
            future_predictions=future_predictions,
        ),
    }