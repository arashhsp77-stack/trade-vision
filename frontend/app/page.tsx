"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

type Trade = {
  id: string;
  public_id: string;
  symbol: string;
  side: string;
  timeframe: string | null;
  leverage: string | null;
  status: string;
  visibility: string;
  entry_price: string;
  exit_price: string | null;
  quantity: string;
  mark_price: string | null;
  unrealized_pnl: string | null;
  net_pnl: string | null;
  created_at: string;
};

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export default function Home() {
  const [token, setToken] = useState("");
  const [trades, setTrades] = useState<Trade[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [syncStatus, setSyncStatus] = useState("Not connected");
  const syncingRef = useRef(false);
  const [form, setForm] = useState({
    symbol: "BTC-SWAP-USDT",
    side: "LONG",
    timeframe: "15m",
    leverage: "5",
    margin_mode: "ISOLATED",
    entry_price: "",
    quantity: "",
    stop_loss: "",
    take_profit: "",
    visibility: "PRIVATE",
    notes: "",
  });

  const openCount = useMemo(() => trades.filter((trade) => trade.status === "OPEN").length, [trades]);
  const closed = useMemo(() => trades.filter((trade) => trade.status === "CLOSED"), [trades]);
  const liveUnrealized = useMemo(
    () => trades.filter((trade) => trade.status === "OPEN").reduce((sum, trade) => sum + Number(trade.unrealized_pnl || 0), 0),
    [trades],
  );

  const loadTrades = useCallback(async () => {
    if (!token) return;
    const response = await fetch(API + "/api/admin/trades", {
      headers: { Authorization: "Bearer " + token },
      cache: "no-store",
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not load trades");
    setTrades(data);
  }, [token]);

  const syncToobit = useCallback(async () => {
    if (!token || syncingRef.current) return;
    syncingRef.current = true;
    setSyncing(true);
    try {
      const response = await fetch(API + "/api/admin/toobit/sync", {
        method: "POST",
        headers: { Authorization: "Bearer " + token },
        cache: "no-store",
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Toobit sync failed");
      await loadTrades();
      setSyncStatus("Connected · checked " + new Date().toLocaleTimeString());
      setMessage(
        "Toobit sync complete: " + data.open_positions + " open positions found; " +
        data.closed_positions_imported + " closed trades newly imported.",
      );
    } catch (error) {
      setSyncStatus("Sync needs attention");
      setMessage(error instanceof Error ? error.message : "Toobit connection error");
    } finally {
      syncingRef.current = false;
      setSyncing(false);
    }
  }, [token, loadTrades]);

  useEffect(() => {
    if (!token) {
      setTrades([]);
      setSyncStatus("Not connected");
      return;
    }
    setSyncStatus("Cloud sync runs independently every minute");
    const refresh = () => {
      void loadTrades().catch((error) => {
        setMessage(error instanceof Error ? error.message : "Could not refresh records");
      });
    };
    refresh();
    const interval = window.setInterval(refresh, 30000);
    return () => window.clearInterval(interval);
  }, [token, loadTrades]);

  function update<K extends keyof typeof form>(key: K, value: (typeof form)[K]) {
    setForm((old) => ({ ...old, [key]: value }));
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      const payload = {
        ...form,
        leverage: form.leverage || null,
        stop_loss: form.stop_loss || null,
        take_profit: form.take_profit || null,
        timeframe: form.timeframe || null,
        margin_mode: form.margin_mode || null,
      };
      const response = await fetch(API + "/api/admin/trades", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Bearer " + token,
        },
        body: JSON.stringify(payload),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Trade registration failed");
      setForm((old) => ({
        ...old,
        entry_price: "",
        quantity: "",
        stop_loss: "",
        take_profit: "",
        notes: "",
      }));
      await loadTrades();
      setMessage("Trade " + data.public_id + " registered successfully.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Unexpected error");
    } finally {
      setBusy(false);
    }
  }

  async function refreshRecords() {
    try {
      await loadTrades();
      setMessage("Trade records refreshed.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not refresh records");
    }
  }

  return (
    <main className="shell">
      <header className="topbar">
        <div>
          <div className="brand">TRADE<span>VISION</span></div>
          <div className="subbrand">TRADER CONTROL CENTER / V1.1</div>
        </div>
        <div className="status"><i /> TOOBIT FUTURES · READ ONLY</div>
      </header>

      <section className="hero">
        <div>
          <p className="eyebrow">PRIVATE ADMIN WORKSPACE</p>
          <h1>Trading command center</h1>
          <p className="muted">Your Toobit USDT-M Futures account syncs in the cloud, even while this dashboard is closed.</p>
        </div>
        <div className="heroMark">TV<span>.</span></div>
      </section>

      <section className="stats">
        <div className="stat"><span>REGISTERED TRADES</span><strong>{trades.length}</strong><small>Manual + Toobit records</small></div>
        <div className="stat"><span>OPEN POSITIONS</span><strong>{openCount}</strong><small>Current open positions</small></div>
        <div className="stat"><span>CLOSED TRADES</span><strong>{closed.length}</strong><small>Recorded outcomes</small></div>
        <div className="stat"><span>OPEN UNREALIZED PNL</span><strong className={liveUnrealized >= 0 ? "positive" : "negative"}>{liveUnrealized.toFixed(2)} <small>USDT</small></strong><small>Exchange-reported value</small></div>
      </section>

      <section className="panel tokenPanel">
        <div>
          <h2>Admin access</h2>
          <p className="muted">Enter the ADMIN_API_TOKEN configured on Render.</p>
          <p className="muted">{syncStatus}</p>
        </div>
        <input
          type="password"
          value={token}
          onChange={(event) => setToken(event.target.value)}
          placeholder="ADMIN_API_TOKEN"
          autoComplete="off"
        />
        <button className="secondary" onClick={refreshRecords} disabled={!token}>Refresh records</button>
        <button className="secondary" onClick={syncToobit} disabled={!token || syncing}>
          {syncing ? "Syncing..." : "Sync Toobit now"}
        </button>
      </section>

      <div className="contentGrid">
        <section className="panel">
          <div className="panelHead">
            <div><p className="eyebrow">NEW POSITION</p><h2>Register trade</h2></div>
            <span className="tag">MANUAL ENTRY</span>
          </div>
          <form onSubmit={submit} className="tradeForm">
            <label>Symbol<input required value={form.symbol} onChange={(event) => update("symbol", event.target.value)} /></label>
            <div className="two">
              <label>Direction<select value={form.side} onChange={(event) => update("side", event.target.value)}><option>LONG</option><option>SHORT</option></select></label>
              <label>Timeframe<input value={form.timeframe} onChange={(event) => update("timeframe", event.target.value)} placeholder="15m" /></label>
            </div>
            <div className="two">
              <label>Entry price<input required type="number" min="0" step="any" value={form.entry_price} onChange={(event) => update("entry_price", event.target.value)} placeholder="e.g. 98500" /></label>
              <label>Quantity (base asset)<input required type="number" min="0" step="any" value={form.quantity} onChange={(event) => update("quantity", event.target.value)} placeholder="e.g. 0.01" /></label>
            </div>
            <div className="three">
              <label>Leverage<input type="number" min="1" max="200" value={form.leverage} onChange={(event) => update("leverage", event.target.value)} /></label>
              <label>Margin<select value={form.margin_mode} onChange={(event) => update("margin_mode", event.target.value)}><option>ISOLATED</option><option>CROSS</option></select></label>
              <label>Publish<select value={form.visibility} onChange={(event) => update("visibility", event.target.value)}><option value="PRIVATE">Private</option><option value="LIVE">Live</option></select></label>
            </div>
            <div className="two">
              <label>Stop loss<input type="number" min="0" step="any" value={form.stop_loss} onChange={(event) => update("stop_loss", event.target.value)} placeholder="Optional" /></label>
              <label>Take profit<input type="number" min="0" step="any" value={form.take_profit} onChange={(event) => update("take_profit", event.target.value)} placeholder="Optional" /></label>
            </div>
            <label>Trade thesis / notes<textarea rows={4} value={form.notes} onChange={(event) => update("notes", event.target.value)} placeholder="Why did you take this trade? What confirms the setup?" /></label>
            <button className="primary" disabled={!token || busy}>{busy ? "Saving..." : "＋ Register trade"}</button>
          </form>
        </section>

        <section className="panel">
          <div className="panelHead">
            <div><p className="eyebrow">TRADE JOURNAL</p><h2>Recent records</h2></div>
            <span className="tag">{trades.length} TOTAL</span>
          </div>
          {trades.length === 0 ? (
            <div className="empty"><div className="emptyIcon">⌁</div><strong>No trade records yet</strong><p>Enter your admin token and sync your Toobit Futures account.</p></div>
          ) : (
            <div className="tableWrap">
              <table>
                <thead><tr><th>MARKET</th><th>BIAS</th><th>ENTRY</th><th>MARK</th><th>OPEN PNL</th><th>STATE</th><th>VISIBILITY</th></tr></thead>
                <tbody>
                  {trades.map((trade) => (
                    <tr key={trade.id}>
                      <td><strong>{trade.symbol}</strong><small>{trade.public_id}</small></td>
                      <td className={trade.side === "LONG" ? "positive" : "negative"}>{trade.side}</td>
                      <td>{Number(trade.entry_price).toLocaleString()}</td>
                      <td>{trade.mark_price ? Number(trade.mark_price).toLocaleString() : "—"}</td>
                      <td className={Number(trade.unrealized_pnl || 0) >= 0 ? "positive" : "negative"}>
                        {trade.unrealized_pnl === null ? "—" : Number(trade.unrealized_pnl).toFixed(3)}
                      </td>
                      <td><span className="state">{trade.status}</span></td>
                      <td>{trade.visibility}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="callout">
            <strong>Automatic sync</strong>
            <p>Cloudflare calls the backend every minute even when this dashboard is closed. This page refreshes saved records every 30 seconds. Synced records are private by default. No orders are placed or changed by Trade Vision.</p>
          </div>
        </section>
      </div>

      {message && <p className="notice">{message}</p>}
      <footer>TRADE VISION © 2026 <span>REAL TRADING · TRANSPARENT JOURNAL</span></footer>
    </main>
  );
}
