import React, { useEffect, useMemo, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './styles.css';

const API = '/api';
const TOKEN_KEY = 'datatrust_auth_token';

function shortAddress(value) {
  if (!value) return '—';
  return `${value.slice(0, 8)}...${value.slice(-6)}`;
}

function formatNumber(value, digits = 2) {
  if (value === undefined || value === null || Number.isNaN(Number(value))) return '—';
  return Number(value).toLocaleString('ru-RU', { maximumFractionDigits: digits });
}

function formatReadiness(value) {
  const labels = {
    ready: 'ready',
    needs_cleaning: 'needs cleaning',
    poor: 'poor',
  };
  return labels[value] || value || '—';
}

function statusLabel(value) {
  const labels = {
    pending: 'на модерации',
    approved: 'одобрен',
    rejected: 'отклонён',
  };
  return labels[value] || value || '—';
}

function roleLabel(value) {
  const labels = {
    buyer: 'Покупатель',
    seller: 'Продавец',
    platform: 'Модератор platform',
  };
  return labels[value] || value || '—';
}

function authHeaders(extraHeaders = {}) {
  const token = localStorage.getItem(TOKEN_KEY);
  return token ? { ...extraHeaders, Authorization: `Bearer ${token}` } : extraHeaders;
}

async function jsonFetch(url, options = {}) {
  const isFormData = options.body instanceof FormData;
  const headers = authHeaders({ ...(isFormData ? {} : { 'Content-Type': 'application/json' }), ...(options.headers || {}) });
  const response = await fetch(url, { ...options, headers });
  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch (_) {
    data = { raw: text };
  }
  if (!response.ok) {
    throw new Error(data?.detail || `HTTP ${response.status}`);
  }
  return data;
}

function ScoreBadge({ score }) {
  const safeScore = Number(score || 0);
  const cls = safeScore >= 80 ? 'good' : safeScore >= 55 ? 'warn' : 'bad';
  return <span className={`score ${cls}`}>{safeScore}/100</span>;
}

function AuthScreen({ onAuth }) {
  const [mode, setMode] = useState('login');
  const [form, setForm] = useState({ email: '', password: '', role: 'buyer', display_name: '' });
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setLoading(true);
    setError('');
    try {
      const endpoint = mode === 'login' ? '/auth/login' : '/auth/register';
      const payload = mode === 'login'
        ? { email: form.email, password: form.password }
        : { email: form.email, password: form.password, role: form.role, display_name: form.display_name };
      const result = await jsonFetch(`${API}${endpoint}`, { method: 'POST', body: JSON.stringify(payload) });
      localStorage.setItem(TOKEN_KEY, result.token);
      onAuth(result.user);
    } catch (exc) {
      setError(exc.message);
    } finally {
      setLoading(false);
    }
  }

  function fillPlatform() {
    setMode('login');
    setForm((prev) => ({ ...prev, email: 'platform@datatrust.local', password: 'platform123' }));
  }

  return (
    <div className="authPage">
      <div className="authHero">
        <p className="eyebrow">Web3 + AI dataset marketplace</p>
        <h1>DataTrust AI</h1>
        <p className="subtitle">
          Войдите или зарегистрируйтесь, чтобы публиковать, модерировать и покупать датасеты от имени конкретного пользователя.
        </p>
      </div>

      <form className="card authCard" onSubmit={submit}>
        <div className="authTabs">
          <button type="button" className={mode === 'login' ? '' : 'secondary'} onClick={() => setMode('login')}>Вход</button>
          <button type="button" className={mode === 'register' ? '' : 'secondary'} onClick={() => setMode('register')}>Регистрация</button>
        </div>

        {error && <div className="alert error">{error}</div>}
        {loading && <div className="alert info">Выполняется операция...</div>}

        <label>Email
          <input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required />
        </label>
        <label>Пароль
          <input type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required minLength="6" />
        </label>

        {mode === 'register' && (
          <>
            <label>Имя / название аккаунта
              <input value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} placeholder="Например, Seller One" />
            </label>
            <label>Роль
              <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
                <option value="buyer">buyer</option>
                <option value="seller">seller</option>
              </select>
            </label>
            <p className="muted small">Роль platform не регистрируется вручную: для неё уже создан отдельный аккаунт модератора.</p>
          </>
        )}

        <button type="submit">{mode === 'login' ? 'Войти' : 'Создать аккаунт'}</button>

        <div className="platformLoginHint">
          <strong>Аккаунт модератора:</strong>
          <span>platform@datatrust.local / platform123</span>
          <button type="button" className="secondary" onClick={fillPlatform}>Подставить данные platform</button>
        </div>
      </form>
    </div>
  );
}

function App() {
  const [currentUser, setCurrentUser] = useState(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [datasets, setDatasets] = useState([]);
  const [wallets, setWallets] = useState(null);
  const [config, setConfig] = useState(null);
  const [transactions, setTransactions] = useState([]);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [buyerFilter, setBuyerFilter] = useState('all');
  const [form, setForm] = useState({
    title: '',
    description: '',
    category: '',
    license: '',
    price_tokens: 25,
  });
  const [file, setFile] = useState(null);
  const [licenseFile, setLicenseFile] = useState(null);
  const [previewReport, setPreviewReport] = useState(null);
  const [platformPreview, setPlatformPreview] = useState({});
  const [previewModal, setPreviewModal] = useState(null);

  const role = currentUser?.role || '';
  const authToken = localStorage.getItem(TOKEN_KEY) || '';
  const totalSupply = wallets?.total_supply_dtai;

  useEffect(() => {
    const token = localStorage.getItem(TOKEN_KEY);
    if (!token) {
      setAuthChecked(true);
      return;
    }
    jsonFetch(`${API}/auth/me`)
      .then((result) => setCurrentUser(result.user))
      .catch(() => {
        localStorage.removeItem(TOKEN_KEY);
        setCurrentUser(null);
      })
      .finally(() => setAuthChecked(true));
  }, []);

  async function refreshAll() {
    if (!currentUser) return;
    setError('');
    try {
      const [cfg, balances, list, txs] = await Promise.all([
        jsonFetch(`${API}/config`),
        jsonFetch(`${API}/wallets`),
        jsonFetch(`${API}/datasets`),
        jsonFetch(`${API}/transactions`),
      ]);
      setConfig(cfg);
      setWallets(balances);
      setDatasets(list.items || []);
      setTransactions(txs.items || []);
    } catch (exc) {
      setError(exc.message);
    }
  }

  useEffect(() => {
    refreshAll();
  }, [currentUser?.id]);

  useEffect(() => {
    if (!previewModal) return undefined;
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') setPreviewModal(null);
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [previewModal]);

  async function handleLogout() {
    try {
      await jsonFetch(`${API}/auth/logout`, { method: 'POST' });
    } catch (_) {
      // Local logout should still work even if backend session has already expired.
    }
    localStorage.removeItem(TOKEN_KEY);
    setCurrentUser(null);
    setDatasets([]);
    setWallets(null);
    setTransactions([]);
    setMessage('');
    setError('');
  }

  async function handleAnalyze(e) {
    e.preventDefault();
    if (role !== 'seller') {
      setError('AI preview доступен только продавцу при подготовке заявки.');
      return;
    }
    if (!file) {
      setError('Сначала выбери CSV-файл.');
      return;
    }
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const data = new FormData();
      data.append('file', file);
      data.append('title', form.title);
      data.append('description', form.description);
      const result = await jsonFetch(`${API}/ai/analyze-preview`, { method: 'POST', body: data });
      setPreviewReport(result.report);
      setMessage('AI-анализ выполнен. Заявку можно отправлять на модерацию.');
    } catch (exc) {
      setError(exc.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleUpload(e) {
    e.preventDefault();
    if (role !== 'seller') {
      setError('Отправлять датасеты на модерацию можно только в аккаунте seller.');
      return;
    }
    if (!file) {
      setError('Сначала выбери CSV-файл.');
      return;
    }
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const data = new FormData();
      data.append('file', file);
      if (licenseFile) data.append('license_file', licenseFile);
      Object.entries(form).forEach(([key, value]) => data.append(key, value));
      const result = await jsonFetch(`${API}/datasets`, { method: 'POST', body: data });
      setMessage(`Заявка отправлена на модерацию. Статус: ${statusLabel(result.dataset.moderation_status)}.`);
      setPreviewReport(result.dataset.ai_report);
      await refreshAll();
    } catch (exc) {
      setError(exc.message);
    } finally {
      setLoading(false);
    }
  }

  async function handlePurchase(dataset) {
    if (role !== 'buyer') {
      setError('Покупать датасеты можно только в аккаунте buyer.');
      return;
    }
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const result = await jsonFetch(`${API}/datasets/${dataset.id}/purchase`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      if (result.already_purchased) {
        setMessage('Этот датасет уже куплен текущим buyer-аккаунтом.');
      } else {
        setMessage(`Покупка выполнена. tx: ${result.tx_hash}`);
      }
      await refreshAll();
    } catch (exc) {
      setError(exc.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleReview(dataset, rating) {
    if (role !== 'buyer') {
      setError('Оценивать датасеты можно только в аккаунте buyer.');
      return;
    }
    if (!dataset.has_access_for_role) {
      setError('Оценку можно поставить только после покупки датасета.');
      return;
    }
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const result = await jsonFetch(`${API}/datasets/${dataset.id}/review`, {
        method: 'POST',
        body: JSON.stringify({ rating }),
      });
      if (result.already_reviewed) {
        const shownRating = result.rating ? ` (${result.rating}/5)` : '';
        setMessage(`Этот датасет уже был оценён текущим покупателем${shownRating}.`);
      } else {
        setMessage(`Оценка ${rating}★ записана в блокчейн. tx: ${result.tx_hash}`);
      }
      await refreshAll();
    } catch (exc) {
      setError(exc.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleFaucet() {
    if (role !== 'buyer') {
      setError('Начисление demo-токенов доступно только buyer-аккаунту.');
      return;
    }
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const result = await jsonFetch(`${API}/tokens/faucet`, {
        method: 'POST',
        body: JSON.stringify({ amount: 5000 }),
      });
      setMessage(`Текущему buyer начислено 5000 DTAI. tx: ${result.tx_hash}`);
      await refreshAll();
    } catch (exc) {
      setError(exc.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleModerationPreview(dataset) {
    if (role !== 'platform') return;
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const result = await jsonFetch(`${API}/datasets/${dataset.id}/ai-preview`, {
        method: 'POST',
        body: JSON.stringify({ note: '' }),
      });
      setPlatformPreview((prev) => ({ ...prev, [dataset.id]: result.report }));
      setMessage(`AI preview обновлён: ${result.report.predicted_category}, score ${result.report.quality_score}/100.`);
      await refreshAll();
    } catch (exc) {
      setError(exc.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleApprove(dataset) {
    if (role !== 'platform') return;
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const result = await jsonFetch(`${API}/datasets/${dataset.id}/moderation/approve`, {
        method: 'POST',
        body: JSON.stringify({ note: 'Одобрено модератором платформы' }),
      });
      setMessage(`Датасет одобрен и зарегистрирован on-chain. ID: ${result.dataset.onchain_id}`);
      await refreshAll();
    } catch (exc) {
      setError(exc.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleReject(dataset) {
    if (role !== 'platform') return;
    const note = window.prompt('Причина отклонения', dataset.moderation_note || 'Не прошёл модерацию');
    if (note === null) return;
    setLoading(true);
    setError('');
    setMessage('');
    try {
      await jsonFetch(`${API}/datasets/${dataset.id}/moderation/reject`, {
        method: 'POST',
        body: JSON.stringify({ note }),
      });
      setMessage('Датасет отклонён модератором.');
      await refreshAll();
    } catch (exc) {
      setError(exc.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleDatasetPreview(dataset) {
    setLoading(true);
    setError('');
    setMessage('');
    try {
      const result = await jsonFetch(`${API}/datasets/${dataset.id}/preview`);
      setPreviewModal({ dataset, preview: result.preview });
    } catch (exc) {
      setError(exc.message);
    } finally {
      setLoading(false);
    }
  }

  const displayedDatasets = useMemo(() => {
    let rows = [...datasets];
    if (role === 'buyer') {
      if (buyerFilter === 'purchased') {
        rows = rows.filter((item) => item.has_access_for_role);
      } else {
        rows.sort((a, b) => {
          const accessDiff = Number(a.has_access_for_role) - Number(b.has_access_for_role);
          if (accessDiff !== 0) return accessDiff;
          return new Date(b.created_at || 0) - new Date(a.created_at || 0);
        });
      }
    }
    if (role === 'platform') {
      const order = { pending: 0, rejected: 1, approved: 2 };
      rows.sort((a, b) => (order[a.moderation_status] ?? 5) - (order[b.moderation_status] ?? 5) || new Date(b.created_at || 0) - new Date(a.created_at || 0));
    }
    return rows;
  }, [datasets, role, buyerFilter]);

  if (!authChecked) {
    return <div className="app"><div className="alert info">Проверяю авторизацию...</div></div>;
  }

  if (!currentUser) {
    return <AuthScreen onAuth={setCurrentUser} />;
  }

  return (
    <div className="app">
      <header className="hero">
        <div>
          <p className="eyebrow">Web3 + AI dataset marketplace</p>
          <h1>DataTrust AI</h1>
          <p className="subtitle">
            Платформа для публикации, проверки, модерации и покупки CSV-датасетов через DTAI и смарт-контракты.
          </p>
        </div>
        <div className="heroCard">
          <span>Smart contracts</span>
          <strong>{config ? 'deployed' : 'loading'}</strong>
          <small>DTAI + DatasetMarketplace</small>
        </div>
      </header>

      {error && <div className="alert error">{error}</div>}
      {message && <div className="alert ok">{message}</div>}
      {loading && <div className="alert info">Выполняется операция...</div>}

      <section className="grid topGrid compactTopGrid">
        <div className="card">
          <h2>Токеномика</h2>
          <div className="metrics">
            <div><span>Token</span><strong>DTAI</strong></div>
            <div><span>Initial emission</span><strong>1 000 000</strong></div>
            <div><span>Max supply</span><strong>10 000 000</strong></div>
            <div><span>Total supply now</span><strong>{formatNumber(totalSupply)}</strong></div>
          </div>
          <p className="muted">
            При покупке 95% уходит продавцу, 3% — в treasury платформы, 2% сжигается.
          </p>
          {role === 'buyer' && (
            <div className="buttonRow faucetRow">
              <button className="secondary" onClick={handleFaucet}>Начислить мне +5000 DTAI</button>
            </div>
          )}
        </div>

        <div className="card">
          <div className="accountHeader">
            <h2>Аккаунт</h2>
            <button className="secondary" onClick={handleLogout}>Выйти</button>
          </div>
          <div className="wallets">
            <div className="walletRow activeWallet">
              <div>
                <strong>{currentUser.display_name || currentUser.email}</strong>
                <small>{roleLabel(role)} · {shortAddress(currentUser.wallet_address)}</small>
              </div>
              <span>{formatNumber(wallets?.current?.dtai)} DTAI</span>
            </div>
            <div className="walletRow">
              <div>
                <strong>ETH для gas</strong>
                <small>локальная сеть Hardhat</small>
              </div>
              <span>{formatNumber(wallets?.current?.eth, 4)} ETH</span>
            </div>
          </div>
        </div>
      </section>

      <section className={`grid mainGrid ${role !== 'seller' ? 'singleColumn fullList' : ''}`}>
        {role === 'seller' && (
          <form className="card formCard" onSubmit={handleUpload}>
            <h2>Новая заявка</h2>
            <label>Название
              <input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} required />
            </label>
            <label>Описание
              <textarea rows="4" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </label>
            <div className="twoCols">
              <label>Категория
                <input value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} />
              </label>
              <label>Цена, DTAI
                <input type="number" min="1" step="0.01" value={form.price_tokens} onChange={(e) => setForm({ ...form, price_tokens: e.target.value })} required />
              </label>
            </div>
            <label>Название лицензии
              <input value={form.license} onChange={(e) => setForm({ ...form, license: e.target.value })} />
            </label>
            <label>PDF лицензии
              <input type="file" accept="application/pdf,.pdf" onChange={(e) => setLicenseFile(e.target.files?.[0] || null)} />
            </label>
            <label>CSV-файл
              <input type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] || null)} required />
            </label>
            <div className="buttonRow">
              <button type="button" className="secondary" onClick={handleAnalyze}>AI preview</button>
              <button type="submit">Отправить на модерацию</button>
            </div>
            {previewReport && <AiReport report={previewReport} />}
          </form>
        )}

        <div className="card listCard">
          <div className="sectionHeader">
            <div>
              <h2>{role === 'seller' ? 'Мои датасеты' : role === 'platform' ? 'Модерация датасетов' : 'Маркетплейс датасетов'}</h2>
              <p className="muted small sectionHint">
                {role === 'seller'
                  ? 'Здесь отображаются только наборы данных текущего seller-аккаунта.'
                  : role === 'buyer'
                    ? 'Покупки и доступ считаются только для текущего buyer-аккаунта.'
                    : 'Модератор видит все заявки, PDF лицензии и AI preview.'}
              </p>
            </div>
            <div className="listControls">
              {role === 'buyer' && (
                <label className="labelInline compactSelect">
                  Показать:
                  <select value={buyerFilter} onChange={(e) => setBuyerFilter(e.target.value)}>
                    <option value="all">все</option>
                    <option value="purchased">купленные</option>
                  </select>
                </label>
              )}
              <button className="secondary" onClick={refreshAll}>Обновить</button>
            </div>
          </div>
          {displayedDatasets.length === 0 ? (
            <div className="empty">Нет датасетов для отображения.</div>
          ) : displayedDatasets.map((dataset) => (
            <DatasetCard
              key={dataset.id}
              dataset={dataset}
              role={role}
              authToken={authToken}
              platformPreviewReport={platformPreview[dataset.id]}
              onPurchase={handlePurchase}
              onReview={handleReview}
              onModerationPreview={handleModerationPreview}
              onApprove={handleApprove}
              onReject={handleReject}
              onPreview={handleDatasetPreview}
            />
          ))}
        </div>
      </section>

      <section className="card">
        <h2>Последние транзакции и действия</h2>
        <div className="txList">
          {transactions.length === 0 && <span className="muted">Записей пока нет.</span>}
          {transactions.map((tx) => (
            <div className="txRow" key={tx.id}>
              <strong>{tx.kind}</strong>
              <span>{shortAddress(tx.actor_address)}</span>
              <code>{shortAddress(tx.tx_hash)}</code>
              <small>{new Date(tx.created_at).toLocaleString('ru-RU')}</small>
            </div>
          ))}
        </div>
      </section>

      {previewModal && (
        <DatasetPreviewModal
          title={previewModal.dataset?.title}
          preview={previewModal.preview}
          onClose={() => setPreviewModal(null)}
        />
      )}
    </div>
  );
}

function AiReport({ report }) {
  return (
    <div className="aiReport">
      <div className="reportHeader">
        <strong>AI Quality Passport</strong>
        <ScoreBadge score={report.quality_score} />
      </div>
      <div className="metrics mini">
        <div><span>Rows</span><strong>{formatNumber(report.rows, 0)}</strong></div>
        <div><span>Columns</span><strong>{formatNumber(report.columns, 0)}</strong></div>
        <div><span>Missing</span><strong>{formatNumber((report.missing_ratio || 0) * 100)}%</strong></div>
        <div><span>Duplicates</span><strong>{formatNumber((report.duplicate_ratio || 0) * 100)}%</strong></div>
        <div><span>Category</span><strong>{report.predicted_category}</strong></div>
        <div><span>ML readiness</span><strong>{formatReadiness(report.ml_readiness)}</strong></div>
        <div><span>Price hint</span><strong>{report.recommended_price_dtai} DTAI</strong></div>
        <div><span>Model version</span><strong>{report.model_version || '—'}</strong></div>
        <div><span>Model confidence</span><strong>{formatNumber((report.dataset_type_confidence || 0) * 100)}%</strong></div>
      </div>
      <div className="pillRow">
        {report.pii?.has_pii_risk && (
          <div className="pill badPill">PII risk: {report.pii.pii_risk_level}</div>
        )}
        {report.ml_readiness && (
          <div className={`pill readinessPill ${report.ml_readiness}`}>ML readiness: {formatReadiness(report.ml_readiness)}</div>
        )}
      </div>
      <ul className="cleanList small">
        {report.recommendations?.map((rec) => <li key={rec}>{rec}</li>)}
      </ul>
    </div>
  );
}

function formatCellValue(value) {
  if (value === null || value === undefined || value === '') return '—';
  const text = String(value);
  return text.length > 90 ? `${text.slice(0, 90)}…` : text;
}

function DatasetPreviewModal({ title, preview, onClose }) {
  const columns = ['_row_number', ...(preview.columns || [])];
  const renderRows = (rows) => rows?.map((row, index) => (
    <tr key={`${row._row_number || index}-${index}`}>
      {columns.map((column) => (
        <td key={column} title={row[column] === null || row[column] === undefined ? '' : String(row[column])}>
          {formatCellValue(row[column])}
        </td>
      ))}
    </tr>
  ));

  return (
    <div className="modalOverlay" onMouseDown={onClose}>
      <div className="previewModal" role="dialog" aria-modal="true" aria-label="Предпросмотр датасета" onMouseDown={(e) => e.stopPropagation()}>
        <button type="button" className="modalClose" onClick={onClose} aria-label="Закрыть предпросмотр">×</button>
        <DatasetPreviewContent title={title} preview={preview} columns={columns} renderRows={renderRows} />
      </div>
    </div>
  );
}

function DatasetPreviewContent({ title, preview, columns, renderRows }) {
  return (
    <div className="datasetPreviewBox modalPreviewBox">
      <div className="previewHeader">
        <div>
          <strong>Предпросмотр датасета{title ? `: ${title}` : ''}</strong>
          <p className="muted small">{preview.note}</p>
        </div>
        <div className="previewCounters">
          <span>{formatNumber(preview.rows_total, 0)} строк</span>
          <span>{formatNumber(preview.columns_total, 0)} колонок</span>
        </div>
      </div>

      <div className="previewTableWrap">
        <table className="previewTable">
          <thead>
            <tr>
              {columns.map((column) => <th key={column}>{column === '_row_number' ? 'row' : column}</th>)}
            </tr>
          </thead>
          <tbody>
            {renderRows(preview.head)}
            {preview.tail?.length > 0 && (
              <tr className="previewDivider">
                <td colSpan={columns.length}>… последние строки …</td>
              </tr>
            )}
            {renderRows(preview.tail)}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function DatasetCard({ dataset, role, authToken, platformPreviewReport, onPurchase, onReview, onModerationPreview, onApprove, onReject, onPreview }) {
  const tokenQuery = authToken ? `?access_token=${encodeURIComponent(authToken)}` : '';
  const downloadUrl = `${API}/datasets/${dataset.id}/download${tokenQuery}`;
  const licenseUrl = `${API}/datasets/${dataset.id}/license${tokenQuery}`;
  const report = dataset.ai_report || {};
  const hasAccess = Boolean(dataset.has_access_for_role);
  const hasReviewed = Boolean(dataset.has_reviewed_for_role);
  const reviewRating = Number(dataset.review_rating_for_role || 0);
  const isApproved = dataset.moderation_status === 'approved';
  const isPending = dataset.moderation_status === 'pending';
  const canBuy = role === 'buyer' && isApproved && !hasAccess;
  const canDownload = Boolean(dataset.can_download_for_role);
  const canReview = role === 'buyer' && hasAccess && !hasReviewed;
  const canModerate = role === 'platform' && dataset.moderation_status !== 'approved';
  const canPreview = (role === 'buyer' && isApproved) || role === 'platform' || role === 'seller';

  const personalStars = reviewRating > 0
    ? `${'★'.repeat(reviewRating)}${'☆'.repeat(5 - reviewRating)}`
    : 'оценено';
  const averageRating = Number(dataset.average_rating || 0);
  const ratingCount = Number(dataset.rating_count || 0);

  return (
    <article className={`datasetCard ${role === 'buyer' && hasAccess ? 'purchasedCard' : ''}`}>
      <div className="datasetTop">
        <div>
          <h3>{dataset.title}</h3>
          <p>{dataset.description || 'Без описания'}</p>
        </div>
        <ScoreBadge score={dataset.ai_score} />
      </div>
      <div className="datasetMeta">
        <span className={`statusPill ${dataset.moderation_status}`}>{statusLabel(dataset.moderation_status)}</span>
        <span>{dataset.category || 'без категории'}</span>
        <span>{dataset.price_tokens} DTAI</span>
        <span>{dataset.onchain_id ? `on-chain #${dataset.onchain_id}` : 'off-chain'}</span>
        <span>{dataset.filename}</span>
        {dataset.license_filename && <span>license: {dataset.license_filename}</span>}
        {role === 'seller' && <span className="ownerPill">мой датасет</span>}
        {role === 'platform' && <span className="platformPill">platform</span>}
        {role === 'buyer' && hasAccess && <span className="accessPill">куплено</span>}
        {role === 'buyer' && hasReviewed && <span className="reviewedPill">оценено</span>}
      </div>
      <div className="hashLine">SHA-256: <code>{shortAddress(dataset.file_hash)}</code></div>
      <div className="datasetStats">
        <span>Rows: {formatNumber(report.rows, 0)}</span>
        <span>Missing: {formatNumber((report.missing_ratio || 0) * 100)}%</span>
        <span>Duplicates: {formatNumber((report.duplicate_ratio || 0) * 100)}%</span>
        <span>ML readiness: {formatReadiness(report.ml_readiness)}</span>
        <span>AI category: {dataset.ai_category || report.predicted_category || '—'}</span>
        <span>Rating: {ratingCount > 0 ? `${averageRating}/5 (${ratingCount})` : 'нет оценок'}</span>
        {role === 'seller' && <span>Продажи: {dataset.purchase_count || 0}</span>}
        {role === 'seller' && <span>Доход: {formatNumber(dataset.seller_revenue_estimate_dtai)} DTAI</span>}
      </div>

      {role === 'platform' && (
        <div className="moderationBox">
          <strong>Проверка модератора</strong>
          <div className="pillRow">
            {dataset.moderation_flags?.map((flag) => (
              <span key={flag.text} className={`pill flagPill ${flag.level}`}>{flag.text}</span>
            ))}
          </div>
          {dataset.moderation_note && <p className="muted small moderationNote">Комментарий: {dataset.moderation_note}</p>}
        </div>
      )}

      <div className="buttonRow actionRow">
        {canBuy && <button onClick={() => onPurchase(dataset)}>Купить</button>}
        {role === 'buyer' && hasAccess && <span className="statusText">Доступ куплен</span>}
        {canPreview && <button type="button" className="secondary" onClick={() => onPreview(dataset)}>Просмотреть фрагмент</button>}
        {canDownload && <a className="buttonLink" href={downloadUrl}>Скачать CSV</a>}
        {dataset.has_license_pdf && <a className="buttonLink secondaryLink" href={licenseUrl} target="_blank" rel="noreferrer">Открыть лицензию</a>}
        {role === 'platform' && <button type="button" className="secondary" onClick={() => onModerationPreview(dataset)}>AI preview</button>}
        {canModerate && <button type="button" onClick={() => onApprove(dataset)}>Одобрить</button>}
        {isPending && role === 'platform' && <button type="button" className="dangerButton" onClick={() => onReject(dataset)}>Отклонить</button>}
      </div>

      {platformPreviewReport && <AiReport report={platformPreviewReport} />}

      {canReview && (
        <div className="reviewBox">
          <span>Оценить датасет:</span>
          <div className="stars">
            {[1, 2, 3, 4, 5].map((rating) => (
              <button
                key={rating}
                type="button"
                className="starButton"
                title={`Поставить ${rating} из 5`}
                onClick={() => onReview(dataset, rating)}
              >
                {'★'.repeat(rating)}{'☆'.repeat(5 - rating)}<span>{rating}</span>
              </button>
            ))}
          </div>
        </div>
      )}
      {role === 'buyer' && hasAccess && hasReviewed && (
        <div className="reviewDoneBox">
          <strong>Оценено:</strong> <span>{personalStars}</span>{reviewRating > 0 && <small>{reviewRating}/5</small>}
        </div>
      )}
    </article>
  );
}

createRoot(document.getElementById('root')).render(<App />);
