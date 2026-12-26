import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  ArrowUp, AudioLines, ChefHat, ChevronDown, Clock3, Compass, Flame, Leaf, MapPin, Mic, ShoppingBag,
  Sparkles, UserRound,
} from 'lucide-react';
import Account, { dietName } from './Account';
import { Cart, Catalog, Checkout, Orders, OrderUpdate } from './Commerce';
import { api, chat } from './api';
import { useVoice } from './voice';
import biryani from './assets/biryani.webp';
import '@fontsource-variable/dm-sans';
import '@fontsource-variable/bricolage-grotesque';
import './styles.css';

const suggestions = [
  { icon: Flame, label: 'Spicy under ₹300', message: 'Find something spicy under ₹300.' },
  { icon: Leaf, label: 'A Jain lunch', message: 'Find me a light Jain lunch.' },
  { icon: Clock3, label: 'Ready in 30 min', message: 'Find me something that arrives in 30 minutes.' },
];

const toolLabels = {
  search_restaurants: 'Search menus', get_menu: 'Read menu', add_to_cart: 'Add to cart', get_cart: 'Check cart',
  view_cart: 'Check cart', update_cart: 'Edit cart', confirm_order: 'Quote order', preview_order: 'Quote order',
  place_order: 'Process approval',
  track_order: 'Track order', cancel_order: 'Cancel order',
};

const id = () => window.crypto.randomUUID?.() || String(Date.now() + Math.random());

function Welcome({ onSend }) {
  return <>
    <div className="welcome">
      <div className="welcome-copy">
        <h1>What are you craving today?</h1>
        <p>Tell Genie what sounds good. Include your budget, diet or how soon you want it.</p>
      </div>
      <div className="welcome-photo">
        <img src={biryani} width="1120" height="747" alt="Hyderabadi biryani with a small bowl of raita" />
      </div>
    </div>
    <div className="suggestions">
      {suggestions.map(({ icon: Icon, label, message }) =>
        <button key={label} onClick={() => onSend(message)}><Icon size={17} />{label}</button>)}
    </div>
  </>;
}

function GenieMark() {
  return <span className="genie-mark"><Sparkles size={16} strokeWidth={1.7} /></span>;
}

function App() {
  const [profile, setProfile] = useState(null);
  const [account, setAccount] = useState(null);
  const [tab, setTab] = useState('genie');
  const [messages, setMessages] = useState([]);
  const [trace, setTrace] = useState([]);
  const [text, setText] = useState('');
  const [quote, setPreview] = useState(null);
  const [revisions, setRevisions] = useState(null);
  const preview = quote && (
    !revisions || (revisions.cart_revision <= quote.revision && revisions.profile_revision <= quote.profile_revision)
  ) ? quote : null;
  const [cart, setCart] = useState(null);
  const [orders, setOrders] = useState([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(null);
  const [editing, setEditing] = useState(false);
  const request = useRef(null);
  const currentReply = useRef(null);
  const presented = useRef(null);
  const threadEnd = useRef(null);

  useEffect(() => {
    api('/profile').then(setProfile).catch((failure) => {
      if (failure.status !== 401) setError(failure.message);
    });
  }, []);

  useEffect(() => {
    if (!profile) return;
    let active = true;
    Promise.all([api('/genie/conversation'), api('/cart')]).then(([conversation, currentCart]) => {
      if (!active) return;
      setMessages(conversation.messages.map((message) => ({ ...message, id: id() })));
      setPreview(conversation.preview);
      setCart(currentCart);
    }).catch((failure) => { if (active) setError(failure.message); });
    const updates = new EventSource('/api/orders/events');
    updates.addEventListener('orders', (event) => setOrders(JSON.parse(event.data)));
    updates.addEventListener('checkout', (event) => setRevisions(JSON.parse(event.data)));
    return () => {
      active = false;
      request.current?.abort();
      updates.close();
    };
  }, [profile]);

  useEffect(() => {
    presented.current = null;
    if (!preview || tab !== 'genie') return;
    const frame = requestAnimationFrame(() => { presented.current = preview.confirmation_id; });
    return () => cancelAnimationFrame(frame);
  }, [preview, tab]);

  useEffect(() => {
    threadEnd.current?.scrollIntoView({ block: 'nearest' });
  }, [messages, preview, error]);

  function startReply(kind) {
    currentReply.current = id();
    setBusy(kind);
    setError('');
    setTrace([]);
  }

  function handleEvent(event, data) {
    if (event === 'user') {
      setMessages((current) => [...current, { role: 'user', content: data, id: id() }]);
    } else if (event === 'delta') {
      const replyId = currentReply.current;
      setMessages((current) => {
        const existing = current.find((message) => message.id === replyId);
        if (!existing) return [...current, { role: 'assistant', content: data, id: replyId }];
        return current.map((message) => message.id === replyId
          ? { ...message, content: message.content + data } : message);
      });
    } else if (event === 'tool') {
      setTrace((current) => {
        if (data.phase === 'start') return [...current.slice(-15), { id: id(), ...data }];
        const index = current.findLastIndex((item) => item.name === data.name && item.phase === 'start');
        return current.map((item, position) => position === index ? { ...item, ...data } : item);
      });
    } else if (event === 'cart') {
      setCart(data);
    } else if (event === 'preview') {
      presented.current = null;
      setPreview(data);
    } else if (event === 'order') {
      setOrders((current) => [data, ...current.filter((order) => order.order_id !== data.order_id)]);
    } else if (event === 'done') {
      setBusy(null);
    } else if (event === 'error' || event === 'voice_error') {
      setError(data);
      if (event === 'error') setBusy(null);
    }
  }

  const voice = useVoice(handleEvent, () => startReply('voice'));

  async function send(payload) {
    if (!profile) {
      setAccount('login');
      return;
    }
    if (busy || request.current) return;
    setTab('genie');
    voice.stopPlayback();
    startReply('text');
    const controller = new AbortController();
    request.current = controller;
    try {
      await chat(payload, handleEvent, controller.signal);
    } catch (failure) {
      if (failure.name !== 'AbortError') setError(failure.message);
    } finally {
      request.current = null;
      setBusy(null);
    }
  }

  function sendText(value) {
    if (!value.trim()) return;
    send({ text: value.trim(), presented_id: presented.current });
    if (profile) setText('');
  }

  async function edit(body) {
    if (editing) return;
    setEditing(true);
    setError('');
    try {
      const next = await api('/cart', { method: 'PATCH', body });
      if (next.revision !== cart?.revision) {
        presented.current = null;
        setPreview(null);
      }
      setCart(next);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setEditing(false);
    }
  }

  async function cancel(orderId) {
    try {
      handleEvent('order', await api(`/orders/${orderId}/cancel`, { method: 'POST' }));
    } catch (failure) {
      setError(failure.message);
    }
  }

  async function logout() {
    try {
      await api('/auth/logout', { method: 'POST' });
      voice.stopPlayback();
      setProfile(null);
      setAccount(null);
      setMessages([]);
      setTrace([]);
      setPreview(null);
      setRevisions(null);
      setCart(null);
      setOrders([]);
      setTab('genie');
    } catch (failure) {
      setError(failure.message);
    }
  }

  function micPress(event) {
    if (!profile) return setAccount('login');
    if (busy === 'text') return;
    if (event.type === 'pointerdown') event.currentTarget.setPointerCapture(event.pointerId);
    voice.press(presented.current);
  }

  return <>
    <header className="site-header">
      <div className="site-inner">
        <button className="wordmark" onClick={() => setTab('genie')} aria-label="Twiggy home">
          <span><ChefHat size={23} strokeWidth={1.7} /></span>Twiggy
        </button>
        <nav className="site-nav" aria-label="Main navigation">
          {[['genie', 'Genie', Sparkles], ['browse', 'Browse', Compass], ['orders', 'Orders', ShoppingBag]].map(
            ([key, label, Icon]) => <button key={key} aria-current={tab === key ? 'page' : undefined}
              onClick={() => { setTab(key); setError(''); }}><Icon size={16} />{label}</button>,
          )}
        </nav>
        <div className="site-actions">
          {profile && <button className="location" onClick={() => setAccount('profile')}>
            <MapPin size={16} />{profile.city}<ChevronDown size={13} />
          </button>}
          <button className="account-button" onClick={() => setAccount(profile ? 'profile' : 'login')}>
            <UserRound size={16} />{profile ? 'Profile' : 'Sign in'}
          </button>
        </div>
      </div>
    </header>
    <main className="workspace">
      <div className="workspace-main">
        {tab === 'genie' && <section aria-label="Genie chat" className="chat">
          <div className="chat-head"><GenieMark /><div><h2>Genie</h2><p>Your food ordering assistant</p></div>
            <span className="language"><AudioLines size={16} /> English &amp; Hinglish</span>
          </div>
          {orders[0] && <OrderUpdate order={orders[0]} onView={() => setTab('orders')} />}
          <div className="chat-scroll">
            {!messages.length && <Welcome onSend={sendText} />}
            <div className="messages" aria-live="polite">
              {messages.map((message) => <div key={message.id} className={'message ' + message.role}>
                {message.role === 'assistant' && <GenieMark />}<p>{message.content}</p>
              </div>)}
              {busy && trace.length === 0 && <p className="working">{busy === 'voice' ? 'Listening for your turn…' : 'Genie is working…'}</p>}
            </div>
            {trace.length > 0 && <details className="trace" open={!!busy || undefined}>
              <summary>Genie activity <span>{trace.length}</span></summary>
              <ul>{trace.map((entry) => <li key={entry.id}>
                <span>{toolLabels[entry.name] || entry.name}</span>
                <small>{entry.phase === 'start' ? 'Working…' : entry.result?.error ? entry.result.message : 'Done'}</small>
              </li>)}</ul>
            </details>}
            {preview && <Checkout preview={preview} busy={!!busy || editing}
              onApprove={() => send({ action: 'approve', presented_id: presented.current })}
              onDismiss={() => send({ action: 'dismiss', presented_id: presented.current })} />}
            {error && <p className="error" role="alert">{error}</p>}
            <div ref={threadEnd} />
          </div>
          <div className="compose">
            {(voice.held || voice.caption) && <p className="caption" aria-live="polite">
              <Mic size={14} /> {voice.caption || 'Listening…'}
            </p>}
            <form onSubmit={(event) => { event.preventDefault(); sendText(text); }}>
              <input aria-label="Message Genie" value={text} maxLength={1500}
                onChange={(event) => setText(event.target.value)} placeholder="Ask Genie about your next meal…" />
              <button type="button" className={'voice-button' + (voice.held ? ' recording' : '')}
                aria-label="Hold to talk" aria-pressed={voice.held} title="Hold to talk" disabled={busy === 'text'}
                onPointerDown={micPress} onPointerUp={voice.release} onPointerCancel={voice.release}
                onLostPointerCapture={voice.release}
                onKeyDown={(event) => {
                  if ([' ', 'Enter'].includes(event.key) && !event.repeat) { event.preventDefault(); micPress(event); }
                }}
                onKeyUp={(event) => {
                  if ([' ', 'Enter'].includes(event.key)) { event.preventDefault(); voice.release(); }
                }}>
                <Mic size={20} strokeWidth={1.8} />
              </button>
              <button className="send-button" disabled={!text.trim() || !!busy || voice.held} aria-label="Send message">
                <ArrowUp size={22} strokeWidth={2.3} />
              </button>
            </form>
            <span className="compose-note">Hold the mic to talk</span>
          </div>
        </section>}
        {tab === 'browse' && <Catalog profile={profile} requireAccount={() => setAccount('login')} onAdd={edit} />}
        {tab === 'orders' && <Orders orders={orders} profile={profile} requireAccount={() => setAccount('login')} onCancel={cancel} />}
        {tab !== 'genie' && error && <p className="error" role="alert">{error}</p>}
      </div>
      <aside className="sidebar">
        <Cart cart={cart} profile={profile} edit={edit} review={() => send({ action: 'preview' })}
          clearLimit={() => send({ action: 'clear_limit' })}
          clearRestrictions={() => send({ action: 'clear_restrictions' })} busy={!!busy || editing} />
        {profile && <section className="preferences">
          <div><Leaf size={18} /><h2>Food preferences</h2></div>
          <p>{dietName[profile.diet]}{profile.allergens.length ? ' · Avoid ' + profile.allergens.join(', ').replaceAll('_', ' ') : ''}</p>
          <button className="text-button" onClick={() => setAccount('profile')}>Edit preferences</button>
        </section>}
      </aside>
    </main>
    {account && <Account mode={account} profile={profile} hasCart={!!cart?.items.length} onClose={() => setAccount(null)}
      onSaved={(next) => { setProfile(next); setAccount(null); }} onLogout={logout} />}
  </>;
}

createRoot(document.getElementById('root')).render(<App />);
