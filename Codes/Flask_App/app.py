from flask import Flask, render_template, request

from model import StockAnalysisError, analyze_stock, build_comparison_chart

app = Flask(__name__)


@app.route("/", methods=["GET", "POST"])
def index():
    analysis = None
    comparison_chart = None
    error_message = None
    ticker = ""
    compare_tickers = ""
    prediction_days = 7

    if request.method == "POST":
        ticker = request.form.get("ticker", "").strip().upper()
        compare_tickers = request.form.get("compare_tickers", "").strip().upper()

        try:
            prediction_days = int(request.form.get("prediction_days", 7))
        except ValueError:
            prediction_days = 7

        prediction_days = max(1, min(prediction_days, 30))

        if not ticker:
            error_message = "Please enter a stock ticker symbol."
        else:
            try:
                analysis = analyze_stock(ticker=ticker, prediction_days=prediction_days)
            except StockAnalysisError as exc:
                error_message = str(exc)
            except Exception:
                error_message = (
                    "Something went wrong while processing this ticker. "
                    "Please try again in a moment."
                )

        if compare_tickers:
            symbols = [s.strip().upper() for s in compare_tickers.split(",") if s.strip()]
            if len(symbols) > 1:
                try:
                    comparison_chart = build_comparison_chart(symbols)
                except StockAnalysisError as exc:
                    error_message = str(exc)

    return render_template(
        "index.html",
        analysis=analysis,
        comparison_chart=comparison_chart,
        error_message=error_message,
        ticker=ticker,
        compare_tickers=compare_tickers,
        prediction_days=prediction_days,
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)