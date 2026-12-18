import React, { useEffect, useState } from "react";
import {
  Activity,
  BarChart3,
  Bell,
  Bot,
  FolderTree,
  Layers,
  LayoutDashboard,
  LogOut,
  Package,
  Settings,
  ShoppingBag,
  Sliders,
  Store,
  Tag,
  Truck,
  Users,
} from "lucide-react";
import { apiRequest, formatInr, getToken, setToken } from "./api";

const NAV_ITEMS = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "profile", label: "Store Profile", icon: Store },
  { id: "telegram", label: "Telegram Bot", icon: Bot },
  { id: "products", label: "Products", icon: Package },
  { id: "categories", label: "Categories", icon: FolderTree },
  { id: "variants", label: "Variants", icon: Layers },
  { id: "coupons", label: "Coupons", icon: Tag },
  { id: "orders", label: "Orders", icon: ShoppingBag },
  { id: "customers", label: "Customers", icon: Users },
  { id: "shipping", label: "Shipping", icon: Truck },
  { id: "notifications", label: "Notifications", icon: Bell },
  { id: "bot_config", label: "Bot Configuration", icon: Sliders },
  { id: "analytics", label: "Analytics", icon: BarChart3 },
  { id: "audit", label: "Activity Logs", icon: Activity },
  { id: "settings", label: "Settings", icon: Settings },
];

export default function App() {
  const [token, setTokenState] = useState(getToken());
  const [authMode, setAuthMode] = useState("login");
  const [authForm, setAuthForm] = useState({ email: "", password: "", store_name: "", full_name: "", contact_phone: "" });
  const [activeTab, setActiveTab] = useState("overview");
  const [flash, setFlash] = useState({ type: "", text: "" });

  const [user, setUser] = useState(null);
  const [merchant, setMerchant] = useState(null);
  const [analytics, setAnalytics] = useState(null);
  const [botData, setBotData] = useState({ bot: null, botfather_instructions: [] });
  const [products, setProducts] = useState([]);
  const [categories, setCategories] = useState([]);
  const [coupons, setCoupons] = useState([]);
  const [orders, setOrders] = useState([]);
  const [customers, setCustomers] = useState([]);
  const [shippingRules, setShippingRules] = useState([]);
  const [notifications, setNotifications] = useState([]);
  const [enquiries, setEnquiries] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [spConfig, setSpConfig] = useState(null);
  const [teamMembers, setTeamMembers] = useState([]);

  // Forms
  const [profileForm, setProfileForm] = useState({});
  const [botTokenInput, setBotTokenInput] = useState("");
  const [catForm, setCatForm] = useState({ name: "", description: "", sort_order: 0 });
  const [prodForm, setProdForm] = useState({ name: "", price_inr: "", stock_quantity: 10, sku: "", category_id: "", description: "" });
  const [selectedProdId, setSelectedProdId] = useState("");
  const [varForm, setVarForm] = useState({ name: "", size: "", color: "", quantity_label: "", price_inr: "", stock_quantity: 5 });
  const [couponForm, setCouponForm] = useState({ code: "", discount_type: "percent", discount_value: 10, min_order_inr: 0, max_uses: "" });
  const [shipForm, setShipForm] = useState({ name: "", rule_type: "flat_default", pincode_pattern: "*", shipping_charge_inr: 0, free_above_inr: "", estimated_days: "3-5 business days", is_serviceable: true });
  const [notifPrefsForm, setNotifPrefsForm] = useState({});
  const [botCfgForm, setBotCfgForm] = useState({});
  const [spForm, setSpForm] = useState({ sampattupay_base_url: "", api_key: "", webhook_secret: "", checkout_mode: "checkout_session" });
  const [teamForm, setTeamForm] = useState({ email: "", password: "", full_name: "", role: "staff" });
  const [replyDrafts, setReplyDrafts] = useState({});

  const notify = (type, text) => {
    setFlash({ type, text });
    setTimeout(() => setFlash({ type: "", text: "" }), 5000);
  };

  async function loadProfileAndOverview() {
    try {
      const [prof, ana] = await Promise.all([
        apiRequest("/api/merchant/profile"),
        apiRequest("/api/analytics/overview"),
      ]);
      setUser(prof.user);
      setMerchant(prof.merchant);
      setProfileForm({
        store_name: prof.merchant.store_name || "",
        description: prof.merchant.description || "",
        contact_email: prof.merchant.contact_email || "",
        contact_phone: prof.merchant.contact_phone || "",
        support_telegram_handle: prof.merchant.support_telegram_handle || "",
      });
      setNotifPrefsForm(prof.merchant.notification_prefs || {});
      setBotCfgForm(prof.merchant.bot_config || {});
      setAnalytics(ana.analytics);
    } catch (e) {
      if (e.status === 401) {
        setToken("");
        setTokenState("");
      } else {
        notify("error", e.message);
      }
    }
  }

  async function loadTabData(tab) {
    try {
      if (tab === "overview" || tab === "analytics") {
        const ana = await apiRequest("/api/analytics/overview");
        setAnalytics(ana.analytics);
      } else if (tab === "telegram") {
        const res = await apiRequest("/api/telegram/bot");
        setBotData(res);
      } else if (tab === "products" || tab === "variants") {
        const [pRes, cRes] = await Promise.all([apiRequest("/api/products"), apiRequest("/api/categories")]);
        setProducts(pRes.products || []);
        setCategories(cRes.categories || []);
        if (!selectedProdId && pRes.products?.length) setSelectedProdId(pRes.products[0].id);
      } else if (tab === "categories") {
        const cRes = await apiRequest("/api/categories");
        setCategories(cRes.categories || []);
      } else if (tab === "coupons") {
        const res = await apiRequest("/api/coupons");
        setCoupons(res.coupons || []);
      } else if (tab === "orders") {
        const res = await apiRequest("/api/orders");
        setOrders(res.orders || []);
      } else if (tab === "customers") {
        const res = await apiRequest("/api/customers");
        setCustomers(res.customers || []);
      } else if (tab === "shipping") {
        const res = await apiRequest("/api/shipping-rules");
        setShippingRules(res.shipping_rules || []);
      } else if (tab === "notifications") {
        const [nRes, eRes] = await Promise.all([apiRequest("/api/notifications"), apiRequest("/api/support/enquiries")]);
        setNotifications(nRes.notifications || []);
        setEnquiries(eRes.enquiries || []);
      } else if (tab === "audit") {
        const res = await apiRequest("/api/merchant/audit-logs");
        setAuditLogs(res.audit_logs || []);
      } else if (tab === "settings") {
        const sp = await apiRequest("/api/merchant/sampattupay-config");
        setSpConfig(sp);
        setSpForm({
          sampattupay_base_url: sp.sampattupay_base_url || "",
          api_key: "",
          webhook_secret: "",
          checkout_mode: sp.checkout_mode || "checkout_session",
        });
        if (user?.role === "owner") {
          const tm = await apiRequest("/api/merchant/team");
          setTeamMembers(tm.members || []);
        }
      }
    } catch (e) {
      notify("error", e.message);
    }
  }

  useEffect(() => {
    if (token) {
      loadProfileAndOverview();
    }
  }, [token]);

  useEffect(() => {
    if (token) {
      loadTabData(activeTab);
    }
  }, [activeTab, token]);

  async function handleAuthSubmit(e) {
    e.preventDefault();
    try {
      const path = authMode === "register" ? "/api/auth/register" : "/api/auth/login";
      const res = await apiRequest(path, { method: "POST", body: authForm });
      setToken(res.token);
      setTokenState(res.token);
      setUser(res.user);
      setMerchant(res.merchant);
      notify("success", authMode === "register" ? "Store account created!" : "Welcome back!");
    } catch (err) {
      notify("error", err.message);
    }
  }

  async function handleLogout() {
    try {
      await apiRequest("/api/auth/logout", { method: "POST" });
    } catch {
      // ignore
    }
    setToken("");
    setTokenState("");
    setUser(null);
    setMerchant(null);
  }

  if (!token) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <div className="auth-brand">PayLoom-Store</div>
          <div className="auth-sub">Multi-Merchant Telegram Commerce • Powered by SampattuPay v6.0</div>
          {flash.text && <div className={`alert ${flash.type}`}>{flash.text}</div>}
          <form onSubmit={handleAuthSubmit}>
            {authMode === "register" && (
              <>
                <div className="field">
                  <label>Store Name</label>
                  <input required value={authForm.store_name} onChange={(e) => setAuthForm({ ...authForm, store_name: e.target.value })} placeholder="e.g. Trendy Gifts" />
                </div>
                <div className="field">
                  <label>Owner Full Name</label>
                  <input value={authForm.full_name} onChange={(e) => setAuthForm({ ...authForm, full_name: e.target.value })} placeholder="Your full name" />
                </div>
              </>
            )}
            <div className="field">
              <label>Merchant Email</label>
              <input type="email" required value={authForm.email} onChange={(e) => setAuthForm({ ...authForm, email: e.target.value })} placeholder="owner@store.in" />
            </div>
            <div className="field">
              <label>Password</label>
              <input type="password" required value={authForm.password} onChange={(e) => setAuthForm({ ...authForm, password: e.target.value })} placeholder="Min 8 chars, upper, lower, digit, symbol" />
            </div>
            <button className="btn" type="submit" style={{ width: "100%", justifyContent: "center" }}>
              {authMode === "register" ? "Create Merchant Store" : "Sign In to Dashboard"}
            </button>
          </form>
          <div style={{ marginTop: 16, textAlign: "center", fontSize: 13 }}>
            {authMode === "login" ? (
              <button className="btn secondary sm" onClick={() => setAuthMode("register")}>New merchant? Register your store</button>
            ) : (
              <button className="btn secondary sm" onClick={() => setAuthMode("login")}>Already registered? Sign in</button>
            )}
          </div>
        </div>
      </div>
    );
  }

  const selectedProduct = products.find((p) => p.id === selectedProdId);

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="sidebar-logo">
          <h1>PayLoom-Store</h1>
          <p>{merchant?.store_name || "Merchant Portal"}</p>
        </div>
        <nav className="nav-list">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                className={`nav-btn ${activeTab === item.id ? "active" : ""}`}
                onClick={() => setActiveTab(item.id)}
              >
                <Icon size={16} />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>
        <button className="nav-btn" onClick={handleLogout} style={{ marginTop: 12, color: "#fca5a5" }}>
          <LogOut size={16} />
          <span>Sign Out</span>
        </button>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div>
            <strong>{NAV_ITEMS.find((n) => n.id === activeTab)?.label}</strong>
            <span style={{ marginLeft: 10, fontSize: 12, color: "#64748b" }}>
              SampattuPay v6.0 • Engine v5.0 • Universal UPI AutoSync v1.5
            </span>
          </div>
          <div style={{ fontSize: 13 }}>
            <span className="badge slate">{user?.role?.toUpperCase()}</span>{" "}
            <span>{user?.email}</span>
          </div>
        </header>

        <main className="content">
          {flash.text && <div className={`alert ${flash.type}`}>{flash.text}</div>}

          {/* 1. OVERVIEW */}
          {activeTab === "overview" && (
            <>
              <div className="kpi-grid">
                <div className="kpi-card"><div className="kpi-label">Verified Revenue</div><div className="kpi-value">{formatInr(analytics?.revenue_paise)}</div></div>
                <div className="kpi-card"><div className="kpi-label">Paid Orders</div><div className="kpi-value">{analytics?.paid_orders ?? 0}</div></div>
                <div className="kpi-card"><div className="kpi-label">Pending Orders</div><div className="kpi-value">{analytics?.pending_orders ?? 0}</div></div>
                <div className="kpi-card"><div className="kpi-label">Active Products</div><div className="kpi-value">{analytics?.products_count ?? 0}</div></div>
                <div className="kpi-card"><div className="kpi-label">Customers</div><div className="kpi-value">{analytics?.customers_count ?? 0}</div></div>
                <div className="kpi-card"><div className="kpi-label">Low Stock Alerts</div><div className="kpi-value">{analytics?.low_stock_products ?? 0}</div></div>
              </div>
              <div className="card">
                <h3>Store Launch Checklist</h3>
                <p style={{ fontSize: 13, color: "#64748b" }}>Complete these steps to go live on Telegram with SampattuPay:</p>
                <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                  <button className="btn secondary" onClick={() => setActiveTab("telegram")}>1. Connect Telegram Bot</button>
                  <button className="btn secondary" onClick={() => setActiveTab("settings")}>2. Configure SampattuPay Keys</button>
                  <button className="btn secondary" onClick={() => setActiveTab("products")}>3. Add Products & Images</button>
                  <button className="btn secondary" onClick={() => setActiveTab("shipping")}>4. Configure Shipping Rules</button>
                </div>
              </div>
            </>
          )}

          {/* 2. STORE PROFILE */}
          {activeTab === "profile" && (
            <div className="card">
              <h2>Store Profile</h2>
              <div className="form-grid">
                <div className="field"><label>Store Name</label><input value={profileForm.store_name || ""} onChange={(e) => setProfileForm({ ...profileForm, store_name: e.target.value })} /></div>
                <div className="field"><label>Contact Email</label><input value={profileForm.contact_email || ""} onChange={(e) => setProfileForm({ ...profileForm, contact_email: e.target.value })} /></div>
                <div className="field"><label>Contact Phone</label><input value={profileForm.contact_phone || ""} onChange={(e) => setProfileForm({ ...profileForm, contact_phone: e.target.value })} /></div>
                <div className="field"><label>Support Telegram Handle</label><input value={profileForm.support_telegram_handle || ""} onChange={(e) => setProfileForm({ ...profileForm, support_telegram_handle: e.target.value })} placeholder="@YourSupport" /></div>
              </div>
              <div className="field"><label>Store Description</label><textarea rows={3} value={profileForm.description || ""} onChange={(e) => setProfileForm({ ...profileForm, description: e.target.value })} /></div>
              <button className="btn" onClick={async () => {
                try {
                  const res = await apiRequest("/api/merchant/profile", { method: "PATCH", body: profileForm });
                  setMerchant(res.merchant);
                  notify("success", "Store profile updated.");
                } catch (e) { notify("error", e.message); }
              }}>Save Profile</button>
              <div style={{ marginTop: 20 }}>
                <label style={{ fontSize: 12, fontWeight: 600 }}>Upload Store Logo (JPEG/PNG/WEBP)</label><br />
                <input type="file" accept="image/*" onChange={async (e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  const fd = new FormData();
                  fd.append("logo", file);
                  try {
                    const res = await apiRequest("/api/merchant/logo", { method: "POST", body: fd, isFormData: true });
                    setMerchant(res.merchant);
                    notify("success", "Logo uploaded.");
                  } catch (err) { notify("error", err.message); }
                }} />
              </div>
            </div>
          )}

          {/* 3. TELEGRAM BOT */}
          {activeTab === "telegram" && (
            <>
              <div className="card">
                <h2>Telegram Bot Connection</h2>
                <p style={{ fontSize: 13, color: "#64748b" }}>Tokens are encrypted at rest and never exposed back to the browser.</p>
                {botData.bot && (
                  <div style={{ marginBottom: 16, padding: 12, background: "#f8fafc", borderRadius: 8 }}>
                    <div><strong>Status:</strong> <span className={`badge ${botData.bot.status === "connected" ? "green" : "amber"}`}>{botData.bot.status}</span></div>
                    <div><strong>Username:</strong> {botData.bot.bot_username ? `@${botData.bot.bot_username}` : "Not connected"}</div>
                    <div className="mono"><strong>Webhook:</strong> {botData.bot.webhook_url || "Not set"}</div>
                  </div>
                )}
                <div className="field">
                  <label>BotFather Token</label>
                  <input type="password" value={botTokenInput} onChange={(e) => setBotTokenInput(e.target.value)} placeholder="123456789:AA..." />
                </div>
                <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                  <button className="btn" onClick={async () => {
                    try {
                      const res = await apiRequest("/api/telegram/bot/connect", { method: "POST", body: { bot_token: botTokenInput } });
                      setBotData({ ...botData, bot: res.bot });
                      setBotTokenInput("");
                      notify("success", `Connected @${res.bot.bot_username}!`);
                    } catch (e) { notify("error", e.message); }
                  }}>Validate & Connect Bot</button>
                  <button className="btn secondary" onClick={async () => {
                    try {
                      const res = await apiRequest("/api/telegram/bot/health");
                      notify("success", `Webhook healthy. Pending updates: ${res.webhook_info?.pending_update_count ?? 0}`);
                    } catch (e) { notify("error", e.message); }
                  }}>Check Webhook Health</button>
                  <button className="btn danger" onClick={async () => {
                    try {
                      const res = await apiRequest("/api/telegram/bot/disconnect", { method: "POST" });
                      setBotData({ ...botData, bot: res.bot });
                      notify("success", "Bot disconnected.");
                    } catch (e) { notify("error", e.message); }
                  }}>Disconnect</button>
                </div>
              </div>
              <div className="card">
                <h3>BotFather Setup Instructions</h3>
                <ol style={{ fontSize: 13, lineHeight: 1.7 }}>
                  {(botData.botfather_instructions || []).map((step, i) => <li key={i}>{step}</li>)}
                </ol>
              </div>
            </>
          )}

          {/* 4. PRODUCTS */}
          {activeTab === "products" && (
            <>
              <div className="card">
                <h2>Add New Product</h2>
                <div className="form-grid">
                  <div className="field"><label>Name</label><input value={prodForm.name} onChange={(e) => setProdForm({ ...prodForm, name: e.target.value })} /></div>
                  <div className="field"><label>Price (INR)</label><input type="number" step="0.01" value={prodForm.price_inr} onChange={(e) => setProdForm({ ...prodForm, price_inr: e.target.value })} /></div>
                  <div className="field"><label>Stock Qty</label><input type="number" value={prodForm.stock_quantity} onChange={(e) => setProdForm({ ...prodForm, stock_quantity: e.target.value })} /></div>
                  <div className="field"><label>SKU</label><input value={prodForm.sku} onChange={(e) => setProdForm({ ...prodForm, sku: e.target.value })} /></div>
                  <div className="field">
                    <label>Category</label>
                    <select value={prodForm.category_id} onChange={(e) => setProdForm({ ...prodForm, category_id: e.target.value })}>
                      <option value="">Uncategorized</option>
                      {categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>
                  </div>
                </div>
                <div className="field"><label>Description</label><textarea rows={2} value={prodForm.description} onChange={(e) => setProdForm({ ...prodForm, description: e.target.value })} /></div>
                <button className="btn" onClick={async () => {
                  try {
                    await apiRequest("/api/products", {
                      method: "POST",
                      body: {
                        name: prodForm.name,
                        price_paise: Math.round(Number(prodForm.price_inr || 0) * 100),
                        stock_quantity: Number(prodForm.stock_quantity || 0),
                        sku: prodForm.sku,
                        category_id: prodForm.category_id || null,
                        description: prodForm.description,
                      },
                    });
                    setProdForm({ name: "", price_inr: "", stock_quantity: 10, sku: "", category_id: "", description: "" });
                    loadTabData("products");
                    notify("success", "Product created.");
                  } catch (e) { notify("error", e.message); }
                }}>Create Product</button>
              </div>
              <div className="card">
                <h3>Catalogue ({products.length})</h3>
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>Product</th><th>Price</th><th>Stock</th><th>Status</th><th>Images (4-8 supported)</th><th>Actions</th></tr></thead>
                    <tbody>
                      {products.map((p) => (
                        <tr key={p.id}>
                          <td><strong>{p.name}</strong><div style={{ fontSize: 11, color: "#64748b" }}>{p.category_name || "No category"} • {p.sku}</div></td>
                          <td>{formatInr(p.price_paise)}</td>
                          <td>{p.stock_quantity}</td>
                          <td><span className={`badge ${p.is_purchasable ? "green" : "amber"}`}>{p.status}</span></td>
                          <td>
                            <div className="gallery-row">
                              {(p.images || []).map((img) => <img key={img.id} src={img.url} alt={img.alt_text} className="thumb" />)}
                            </div>
                            <input type="file" accept="image/*" style={{ marginTop: 6, fontSize: 11 }} onChange={async (e) => {
                              const file = e.target.files?.[0];
                              if (!file) return;
                              const fd = new FormData();
                              fd.append("image", file);
                              try {
                                await apiRequest(`/api/products/${p.id}/images`, { method: "POST", body: fd, isFormData: true });
                                loadTabData("products");
                                notify("success", "Product image uploaded.");
                              } catch (err) { notify("error", err.message); }
                            }} />
                          </td>
                          <td>
                            <button className="btn danger sm" onClick={async () => {
                              await apiRequest(`/api/products/${p.id}`, { method: "DELETE" });
                              loadTabData("products");
                            }}>Archive</button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}

          {/* 5. CATEGORIES */}
          {activeTab === "categories" && (
            <div className="card">
              <h2>Categories</h2>
              <div className="form-grid">
                <div className="field"><label>Name</label><input value={catForm.name} onChange={(e) => setCatForm({ ...catForm, name: e.target.value })} /></div>
                <div className="field"><label>Description</label><input value={catForm.description} onChange={(e) => setCatForm({ ...catForm, description: e.target.value })} /></div>
                <div className="field"><label>Sort Order</label><input type="number" value={catForm.sort_order} onChange={(e) => setCatForm({ ...catForm, sort_order: Number(e.target.value) })} /></div>
              </div>
              <button className="btn" onClick={async () => {
                try {
                  await apiRequest("/api/categories", { method: "POST", body: catForm });
                  setCatForm({ name: "", description: "", sort_order: 0 });
                  loadTabData("categories");
                  notify("success", "Category created.");
                } catch (e) { notify("error", e.message); }
              }}>Add Category</button>
              <table style={{ marginTop: 16 }}>
                <thead><tr><th>Name</th><th>Slug</th><th>Order</th><th>Actions</th></tr></thead>
                <tbody>
                  {categories.map((c) => (
                    <tr key={c.id}>
                      <td>{c.name}</td><td className="mono">{c.slug}</td><td>{c.sort_order}</td>
                      <td><button className="btn danger sm" onClick={async () => { await apiRequest(`/api/categories/${c.id}`, { method: "DELETE" }); loadTabData("categories"); }}>Delete</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* 6. VARIANTS */}
          {activeTab === "variants" && (
            <div className="card">
              <h2>Product Variants</h2>
              <div className="field">
                <label>Select Product</label>
                <select value={selectedProdId} onChange={(e) => setSelectedProdId(e.target.value)}>
                  {products.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </div>
              {selectedProduct && (
                <>
                  <div className="form-grid">
                    <div className="field"><label>Variant Name</label><input value={varForm.name} onChange={(e) => setVarForm({ ...varForm, name: e.target.value })} placeholder="Large / Blue" /></div>
                    <div className="field"><label>Size</label><input value={varForm.size} onChange={(e) => setVarForm({ ...varForm, size: e.target.value })} /></div>
                    <div className="field"><label>Color</label><input value={varForm.color} onChange={(e) => setVarForm({ ...varForm, color: e.target.value })} /></div>
                    <div className="field"><label>Price Override (INR, optional)</label><input type="number" step="0.01" value={varForm.price_inr} onChange={(e) => setVarForm({ ...varForm, price_inr: e.target.value })} /></div>
                    <div className="field"><label>Stock</label><input type="number" value={varForm.stock_quantity} onChange={(e) => setVarForm({ ...varForm, stock_quantity: Number(e.target.value) })} /></div>
                  </div>
                  <button className="btn" onClick={async () => {
                    try {
                      await apiRequest(`/api/products/${selectedProduct.id}/variants`, {
                        method: "POST",
                        body: {
                          ...varForm,
                          price_paise: varForm.price_inr ? Math.round(Number(varForm.price_inr) * 100) : null,
                        },
                      });
                      setVarForm({ name: "", size: "", color: "", quantity_label: "", price_inr: "", stock_quantity: 5 });
                      loadTabData("products");
                      notify("success", "Variant added.");
                    } catch (e) { notify("error", e.message); }
                  }}>Add Variant</button>
                  <table style={{ marginTop: 16 }}>
                    <thead><tr><th>Variant</th><th>Size / Color</th><th>Effective Price</th><th>Stock</th></tr></thead>
                    <tbody>
                      {(selectedProduct.variants || []).map((v) => (
                        <tr key={v.id}><td>{v.name}</td><td>{v.size} / {v.color}</td><td>{formatInr(v.effective_price_paise)}</td><td>{v.stock_quantity}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
            </div>
          )}

          {/* 7. COUPONS */}
          {activeTab === "coupons" && (
            <div className="card">
              <h2>Coupons & Discounts</h2>
              <div className="form-grid">
                <div className="field"><label>Code</label><input value={couponForm.code} onChange={(e) => setCouponForm({ ...couponForm, code: e.target.value.toUpperCase() })} placeholder="SAVE10" /></div>
                <div className="field">
                  <label>Type</label>
                  <select value={couponForm.discount_type} onChange={(e) => setCouponForm({ ...couponForm, discount_type: e.target.value })}>
                    <option value="percent">Percentage (%)</option>
                    <option value="flat">Flat Amount (Paise)</option>
                  </select>
                </div>
                <div className="field"><label>Value</label><input type="number" value={couponForm.discount_value} onChange={(e) => setCouponForm({ ...couponForm, discount_value: Number(e.target.value) })} /></div>
                <div className="field"><label>Min Order (INR)</label><input type="number" value={couponForm.min_order_inr} onChange={(e) => setCouponForm({ ...couponForm, min_order_inr: Number(e.target.value) })} /></div>
                <div className="field"><label>Max Uses (blank = unlimited)</label><input type="number" value={couponForm.max_uses} onChange={(e) => setCouponForm({ ...couponForm, max_uses: e.target.value })} /></div>
              </div>
              <button className="btn" onClick={async () => {
                try {
                  await apiRequest("/api/coupons", {
                    method: "POST",
                    body: {
                      code: couponForm.code,
                      discount_type: couponForm.discount_type,
                      discount_value: couponForm.discount_value,
                      min_order_paise: Math.round(Number(couponForm.min_order_inr || 0) * 100),
                      max_uses: couponForm.max_uses === "" ? null : Number(couponForm.max_uses),
                    },
                  });
                  setCouponForm({ code: "", discount_type: "percent", discount_value: 10, min_order_inr: 0, max_uses: "" });
                  loadTabData("coupons");
                  notify("success", "Coupon created.");
                } catch (e) { notify("error", e.message); }
              }}>Create Coupon</button>
              <table style={{ marginTop: 16 }}>
                <thead><tr><th>Code</th><th>Discount</th><th>Uses</th><th>Status</th><th>Action</th></tr></thead>
                <tbody>
                  {coupons.map((c) => (
                    <tr key={c.id}>
                      <td className="mono"><strong>{c.code}</strong></td>
                      <td>{c.discount_type === "percent" ? `${c.discount_value}%` : formatInr(c.discount_value)}</td>
                      <td>{c.uses_count} / {c.max_uses ?? "∞"}</td>
                      <td><span className={`badge ${c.is_active ? "green" : "slate"}`}>{c.is_active ? "Active" : "Inactive"}</span></td>
                      <td><button className="btn danger sm" onClick={async () => { await apiRequest(`/api/coupons/${c.id}`, { method: "DELETE" }); loadTabData("coupons"); }}>Delete</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* 8. ORDERS */}
          {activeTab === "orders" && (
            <div className="card">
              <h2>Orders & Fulfilment</h2>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Order</th><th>Customer</th><th>Total</th><th>Payment (SampattuPay)</th><th>Fulfilment</th><th>Actions</th></tr></thead>
                  <tbody>
                    {orders.map((o) => (
                      <tr key={o.id}>
                        <td className="mono"><strong>{o.order_number}</strong><div style={{ fontSize: 11 }}>{o.sampattupay_utr ? `UTR: ${o.sampattupay_utr}` : ""}</div></td>
                        <td>{o.customer_name}<div style={{ fontSize: 11, color: "#64748b" }}>{o.customer_phone}</div></td>
                        <td><strong>{formatInr(o.total_paise)}</strong></td>
                        <td><span className={`badge ${o.payment_status === "paid" ? "green" : o.payment_status === "pending" ? "amber" : "red"}`}>{o.payment_status}</span></td>
                        <td>
                          <select value={o.fulfilment_status} onChange={async (e) => {
                            try {
                              await apiRequest(`/api/orders/${o.id}/fulfilment`, { method: "PATCH", body: { fulfilment_status: e.target.value } });
                              loadTabData("orders");
                              notify("success", `Order updated to ${e.target.value}.`);
                            } catch (err) { notify("error", err.message); }
                          }}>
                            {["pending", "confirmed", "packed", "shipped", "delivered", "cancelled"].map((st) => <option key={st} value={st}>{st}</option>)}
                          </select>
                        </td>
                        <td>
                          <button className="btn secondary sm" onClick={async () => {
                            try {
                              await apiRequest(`/api/orders/${o.id}/sync-payment`, { method: "POST" });
                              loadTabData("orders");
                              notify("success", "Synced payment status with SampattuPay.");
                            } catch (err) { notify("error", err.message); }
                          }}>Recheck Payment</button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* 9. CUSTOMERS */}
          {activeTab === "customers" && (
            <div className="card">
              <h2>Telegram Customers ({customers.length})</h2>
              <table>
                <thead><tr><th>Name</th><th>Telegram</th><th>Phone</th><th>Orders</th><th>Addresses</th></tr></thead>
                <tbody>
                  {customers.map((c) => (
                    <tr key={c.id}>
                      <td>{c.full_name || "—"}</td>
                      <td className="mono">@{c.username || c.telegram_user_id}</td>
                      <td>{c.phone || "—"}</td>
                      <td>{c.order_count}</td>
                      <td>{(c.addresses || []).map((a) => `${a.city} (${a.pincode})`).join("; ") || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* 10. SHIPPING */}
          {activeTab === "shipping" && (
            <div className="card">
              <h2>Shipping Rules & Pincode Serviceability</h2>
              <div className="form-grid">
                <div className="field"><label>Rule Name</label><input value={shipForm.name} onChange={(e) => setShipForm({ ...shipForm, name: e.target.value })} placeholder="Bengaluru Metro" /></div>
                <div className="field">
                  <label>Rule Type</label>
                  <select value={shipForm.rule_type} onChange={(e) => setShipForm({ ...shipForm, rule_type: e.target.value })}>
                    <option value="flat_default">Flat / Default</option>
                    <option value="pincode_prefix">Pincode Prefix (e.g. 560)</option>
                    <option value="pincode_exact">Exact Pincode(s)</option>
                  </select>
                </div>
                <div className="field"><label>Pincode Pattern</label><input value={shipForm.pincode_pattern} onChange={(e) => setShipForm({ ...shipForm, pincode_pattern: e.target.value })} placeholder="560001,560002 or *" /></div>
                <div className="field"><label>Charge (INR)</label><input type="number" value={shipForm.shipping_charge_inr} onChange={(e) => setShipForm({ ...shipForm, shipping_charge_inr: Number(e.target.value) })} /></div>
                <div className="field"><label>Free Above (INR, optional)</label><input type="number" value={shipForm.free_above_inr} onChange={(e) => setShipForm({ ...shipForm, free_above_inr: e.target.value })} /></div>
                <div className="field"><label>Est. Delivery</label><input value={shipForm.estimated_days} onChange={(e) => setShipForm({ ...shipForm, estimated_days: e.target.value })} /></div>
              </div>
              <button className="btn" onClick={async () => {
                try {
                  await apiRequest("/api/shipping-rules", {
                    method: "POST",
                    body: {
                      ...shipForm,
                      shipping_charge_paise: Math.round(Number(shipForm.shipping_charge_inr || 0) * 100),
                      free_above_paise: shipForm.free_above_inr === "" ? null : Math.round(Number(shipForm.free_above_inr) * 100),
                    },
                  });
                  loadTabData("shipping");
                  notify("success", "Shipping rule saved.");
                } catch (e) { notify("error", e.message); }
              }}>Add Shipping Rule</button>
              <table style={{ marginTop: 16 }}>
                <thead><tr><th>Rule</th><th>Type / Pattern</th><th>Serviceable</th><th>Charge</th><th>Action</th></tr></thead>
                <tbody>
                  {shippingRules.map((r) => (
                    <tr key={r.id}>
                      <td>{r.name}</td><td className="mono">{r.rule_type}: {r.pincode_pattern}</td>
                      <td><span className={`badge ${r.is_serviceable ? "green" : "red"}`}>{r.is_serviceable ? "Yes" : "Blocked"}</span></td>
                      <td>{formatInr(r.shipping_charge_paise)}</td>
                      <td><button className="btn danger sm" onClick={async () => { await apiRequest(`/api/shipping-rules/${r.id}`, { method: "DELETE" }); loadTabData("shipping"); }}>Delete</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* 11. NOTIFICATIONS & SUPPORT */}
          {activeTab === "notifications" && (
            <>
              <div className="card">
                <h2>Merchant Telegram Alert Preferences</h2>
                <div className="field"><label>Merchant Telegram Chat ID</label><input value={notifPrefsForm.merchant_telegram_chat_id || ""} onChange={(e) => setNotifPrefsForm({ ...notifPrefsForm, merchant_telegram_chat_id: e.target.value })} placeholder="Your numeric Telegram chat ID" /></div>
                <button className="btn" onClick={async () => {
                  try {
                    await apiRequest("/api/merchant/notifications", { method: "PATCH", body: notifPrefsForm });
                    notify("success", "Notification preferences updated.");
                  } catch (e) { notify("error", e.message); }
                }}>Save Notification Settings</button>
              </div>
              <div className="card">
                <h3>Customer Support Enquiries ({enquiries.length})</h3>
                {enquiries.map((enq) => (
                  <div key={enq.id} style={{ padding: 12, border: "1px solid #e2e8f0", borderRadius: 8, marginBottom: 10 }}>
                    <div><strong>{enq.customer_name}</strong> <span className="badge slate">{enq.status}</span></div>
                    <p style={{ margin: "6px 0" }}>{enq.message}</p>
                    <div style={{ display: "flex", gap: 8 }}>
                      <input style={{ flex: 1, padding: 8 }} placeholder="Type reply to send via Telegram..." value={replyDrafts[enq.id] || ""} onChange={(e) => setReplyDrafts({ ...replyDrafts, [enq.id]: e.target.value })} />
                      <button className="btn sm" onClick={async () => {
                        try {
                          await apiRequest(`/api/support/enquiries/${enq.id}/reply`, { method: "POST", body: { reply: replyDrafts[enq.id] } });
                          loadTabData("notifications");
                          notify("success", "Reply sent to customer on Telegram.");
                        } catch (e) { notify("error", e.message); }
                      }}>Send Reply</button>
                    </div>
                  </div>
                ))}
              </div>
              <div className="card">
                <h3>Recent Notification Delivery Log ({notifications.length})</h3>
                <table>
                  <thead><tr><th>Recipient</th><th>Event</th><th>Status</th><th>Time</th></tr></thead>
                  <tbody>
                    {notifications.map((n) => (
                      <tr key={n.id}><td>{n.recipient_type} ({n.recipient_chat_id})</td><td className="mono">{n.event_key}</td><td><span className={`badge ${n.status === "sent" ? "green" : "amber"}`}>{n.status}</span></td><td>{new Date(n.created_at).toLocaleString()}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {/* 12. BOT CONFIGURATION */}
          {activeTab === "bot_config" && (
            <div className="card">
              <h2>Telegram Bot Storefront Configuration</h2>
              <div className="field"><label>Welcome Message (/start)</label><textarea rows={3} value={botCfgForm.welcome_message || ""} onChange={(e) => setBotCfgForm({ ...botCfgForm, welcome_message: e.target.value })} /></div>
              <div className="field"><label>Customer Support Prompt</label><textarea rows={2} value={botCfgForm.support_message || ""} onChange={(e) => setBotCfgForm({ ...botCfgForm, support_message: e.target.value })} /></div>
              <button className="btn" onClick={async () => {
                try {
                  await apiRequest("/api/merchant/bot-config", { method: "PATCH", body: botCfgForm });
                  notify("success", "Bot configuration saved.");
                } catch (e) { notify("error", e.message); }
              }}>Save Bot Configuration</button>
            </div>
          )}

          {/* 13. ANALYTICS */}
          {activeTab === "analytics" && (
            <div className="card">
              <h2>Store Analytics</h2>
              <div className="kpi-grid">
                <div className="kpi-card"><div className="kpi-label">Total Revenue</div><div className="kpi-value">{formatInr(analytics?.revenue_paise)}</div></div>
                <div className="kpi-card"><div className="kpi-label">Average Order Value</div><div className="kpi-value">₹{analytics?.average_order_value_inr ?? 0}</div></div>
                <div className="kpi-card"><div className="kpi-label">Total Orders</div><div className="kpi-value">{analytics?.total_orders ?? 0}</div></div>
                <div className="kpi-card"><div className="kpi-label">Active Coupons</div><div className="kpi-value">{analytics?.active_coupons_count ?? 0}</div></div>
              </div>
              <pre className="mono" style={{ background: "#f8fafc", padding: 12, borderRadius: 8 }}>
                {JSON.stringify({ payment_breakdown: analytics?.payment_breakdown, fulfilment_breakdown: analytics?.fulfilment_breakdown }, null, 2)}
              </pre>
            </div>
          )}

          {/* 14. ACTIVITY LOGS */}
          {activeTab === "audit" && (
            <div className="card">
              <h2>Security & Activity Audit Logs</h2>
              <table>
                <thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Resource</th><th>IP</th></tr></thead>
                <tbody>
                  {auditLogs.map((l) => (
                    <tr key={l.id}>
                      <td>{new Date(l.created_at).toLocaleString()}</td>
                      <td>{l.actor_email}</td>
                      <td className="mono">{l.action}</td>
                      <td>{l.resource_type}</td>
                      <td className="mono">{l.ip_address || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* 15. SETTINGS (SAMPATTUPAY & TEAM) */}
          {activeTab === "settings" && (
            <>
              <div className="card">
                <h2>SampattuPay v6.0 Integration Settings</h2>
                <p style={{ fontSize: 13, color: "#64748b" }}>
                  Connect your existing SampattuPay merchant credentials. Credentials are encrypted at rest and never returned in plaintext.
                </p>
                {spConfig && (
                  <div style={{ marginBottom: 14, padding: 12, background: "#f8fafc", borderRadius: 8 }}>
                    <div className="mono"><strong>Your PayLoom-Store Webhook URL (paste into SampattuPay):</strong> {spConfig.payloom_store_webhook_url}</div>
                    <div style={{ fontSize: 12, marginTop: 4 }}>Saved API Key: <span className="mono">{spConfig.api_key_masked || "Not set"}</span> • Webhook Secret: <span className="mono">{spConfig.webhook_secret_masked || "Not set"}</span></div>
                  </div>
                )}
                <div className="form-grid">
                  <div className="field"><label>SampattuPay Base URL</label><input value={spForm.sampattupay_base_url} onChange={(e) => setSpForm({ ...spForm, sampattupay_base_url: e.target.value })} /></div>
                  <div className="field">
                    <label>Checkout Mode</label>
                    <select value={spForm.checkout_mode} onChange={(e) => setSpForm({ ...spForm, checkout_mode: e.target.value })}>
                      <option value="checkout_session">Server-Locked Checkout Session (Recommended)</option>
                      <option value="embed_upi">Direct UPI AutoSync Embed</option>
                    </select>
                  </div>
                  <div className="field"><label>SampattuPay API Key (leave blank to keep current)</label><input type="password" value={spForm.api_key} onChange={(e) => setSpForm({ ...spForm, api_key: e.target.value })} /></div>
                  <div className="field"><label>SampattuPay Webhook Secret (leave blank to keep current)</label><input type="password" value={spForm.webhook_secret} onChange={(e) => setSpForm({ ...spForm, webhook_secret: e.target.value })} /></div>
                </div>
                <button className="btn" onClick={async () => {
                  try {
                    const res = await apiRequest("/api/merchant/sampattupay-config", { method: "PATCH", body: spForm });
                    setSpConfig(res);
                    setSpForm({ ...spForm, api_key: "", webhook_secret: "" });
                    notify("success", "SampattuPay configuration encrypted and saved.");
                  } catch (e) { notify("error", e.message); }
                }}>Save SampattuPay Config</button>
              </div>
              {user?.role === "owner" && (
                <div className="card">
                  <h3>Team Members (RBAC)</h3>
                  <div className="form-grid">
                    <div className="field"><label>Email</label><input value={teamForm.email} onChange={(e) => setTeamForm({ ...teamForm, email: e.target.value })} /></div>
                    <div className="field"><label>Full Name</label><input value={teamForm.full_name} onChange={(e) => setTeamForm({ ...teamForm, full_name: e.target.value })} /></div>
                    <div className="field"><label>Password</label><input type="password" value={teamForm.password} onChange={(e) => setTeamForm({ ...teamForm, password: e.target.value })} /></div>
                    <div className="field">
                      <label>Role</label>
                      <select value={teamForm.role} onChange={(e) => setTeamForm({ ...teamForm, role: e.target.value })}>
                        <option value="manager">Manager</option>
                        <option value="staff">Staff</option>
                      </select>
                    </div>
                  </div>
                  <button className="btn" onClick={async () => {
                    try {
                      await apiRequest("/api/merchant/team", { method: "POST", body: teamForm });
                      setTeamForm({ email: "", password: "", full_name: "", role: "staff" });
                      loadTabData("settings");
                      notify("success", "Team member added.");
                    } catch (e) { notify("error", e.message); }
                  }}>Add Team Member</button>
                  <table style={{ marginTop: 14 }}>
                    <thead><tr><th>Name</th><th>Email</th><th>Role</th></tr></thead>
                    <tbody>
                      {teamMembers.map((m) => <tr key={m.id}><td>{m.full_name}</td><td>{m.email}</td><td><span className="badge slate">{m.role}</span></td></tr>)}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
