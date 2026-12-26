import { useEffect, useState } from 'react';
import { ArrowLeft, Clock3, Minus, Plus, Search, ShoppingBag, Star, Truck } from 'lucide-react';
import { dietName } from './Account';
import { api, price } from './api';

export function Cart({ cart, edit, review, clearLimit, clearRestrictions, busy, profile }) {
  const items = cart?.items ?? [];
  const restrictions = cart?.order_restrictions;
  const excluded = restrictions?.allergens?.join(', ').replaceAll('_', ' ');
  return (
    <section className="cart-panel">
      <div className="cart-title">
        <h2>Your cart</h2>
        <span className="cart-count">{items.reduce((total, item) => total + item.quantity, 0)}</span>
      </div>
      {items.length ? <div className="cart-body">
        <p className="restaurant-name">{cart.restaurant_name}</p>
        {items.map((item) => <div className="cart-line" key={item.dish_id}>
          <div><strong>{item.name}</strong><small>{price(item.line_total)}</small></div>
          <div className="quantity">
            <button type="button" aria-label={'Remove one ' + item.name} disabled={busy}
              onClick={() => edit({ dish_id: item.dish_id, quantity: item.quantity - 1 })}><Minus size={14} /></button>
            <span>{item.quantity}</span>
            <button type="button" aria-label={'Add one ' + item.name} disabled={busy}
              onClick={() => edit({ dish_id: item.dish_id, quantity: item.quantity + 1 })}><Plus size={14} /></button>
          </div>
        </div>)}
        <div className="total"><span>Estimated total</span><strong>{price(cart.total)}</strong></div>
        {cart.eta_minutes == null
          ? <p className="hint">This cart is from another delivery city.</p>
          : <p className="hint"><Clock3 size={15} /> {cart.eta_minutes} min estimated delivery</p>}
        {cart.above_saved_budget && <p className="budget-note">Above saved budget of {price(cart.saved_budget)}</p>}
        {cart.eta_minutes == null
          ? <button type="button" className="primary wide" onClick={() => edit({ clear: true })}
              disabled={busy}>Clear cart</button>
          : <button type="button" className="primary wide" onClick={review} disabled={busy}>Review order</button>}
      </div> : <div className="cart-empty">
        <span className="bag-outline"><ShoppingBag size={29} strokeWidth={1.25} /></span>
        <strong>Your cart is empty</strong>
        <p>Ask Genie for a dish or browse the menu.</p>
      </div>}
      {(cart?.order_limit || profile?.budget || restrictions) && <div className="cart-footer">
        {profile?.budget && <span>Saved budget <b>{price(profile.budget)}</b></span>}
        {cart?.order_limit && <span>Order limit <b>{price(cart.order_limit)}</b>
          <button className="text-button" type="button" onClick={clearLimit} disabled={busy}>Clear limit</button>
        </span>}
        {restrictions && <div>
          <strong>This order</strong>
          <p>{[dietName[restrictions.diet], excluded && 'Avoid ' + excluded].filter(Boolean).join(' · ')}</p>
          <button className="text-button" type="button" onClick={clearRestrictions} disabled={busy}>
            Clear order restrictions
          </button>
        </div>}
      </div>}
    </section>
  );
}

export function Checkout({ preview, busy, onApprove, onDismiss }) {
  const [at, setAt] = useState(Date.now());
  useEffect(() => {
    setAt(Date.now());
    const timer = setInterval(() => setAt(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [preview.confirmation_id]);
  const time = Math.max(0, Math.ceil((Date.parse(preview.expires_at) - at) / 1000));
  const expiry = time ? `${Math.floor(time / 60)}:${String(time % 60).padStart(2, '0')}` : 'Expired';
  return <section className="checkout" aria-label="Order preview">
    <div className="checkout-head">
      <div><h3>{preview.stage === 2 ? 'Second approval' : 'Review your order'}</h3>
        <p>{preview.restaurant_name}</p></div>
      <span><Clock3 size={14} /> {expiry}</span>
    </div>
    <ul>{preview.items.map((item) => <li key={item.dish_id}>
      <span>{item.quantity} × {item.name}</span><b>{price(item.line_total)}</b>
    </li>)}</ul>
    <div className="total"><span>Total · {preview.eta_minutes} min ETA</span><strong>{price(preview.total)}</strong></div>
    {preview.above_saved_budget && <p className="budget-note">This exceeds your saved {price(preview.saved_budget)} budget.</p>}
    {preview.approval_count === 2 && <p className="hint">Approval {preview.stage} of 2</p>}
    <div className="checkout-actions">
      <button className="primary" disabled={busy || !time} onClick={onApprove}>
        {preview.stage === 1 && preview.approval_count === 2 ? 'Approve and continue' : 'Approve and place order'}
      </button>
      <button className="text-button" disabled={busy} onClick={onDismiss}>Dismiss</button>
    </div>
    <small className="hint">Simulated payment</small>
  </section>;
}

export function Catalog({ profile, requireAccount, onAdd }) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('');
  const [results, setResults] = useState(null);
  const [menu, setMenu] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!profile) return;
    const request = new AbortController();
    setResults(null);
    setMenu(null);
    setError('');
    api('/restaurants?' + new URLSearchParams({ query: filter }), { signal: request.signal })
      .then((data) => setResults(data.restaurants))
      .catch((failure) => { if (failure.name !== 'AbortError') setError(failure.message); });
    return () => request.abort();
  }, [profile, filter]);
  async function choose(restaurantId) {
    setError('');
    try {
      setMenu(await api(`/restaurants/${restaurantId}/menu`));
    } catch (failure) {
      setError(failure.message);
    }
  }
  return <section className="browse">
    <h1>{menu ? menu.name : 'Browse the menu'}</h1>
    {!profile ? <div className="plain-empty">
      <p>Sign in to see open restaurants and dishes for your city and preferences.</p>
      <button className="primary" onClick={requireAccount}>Sign in</button>
    </div> : <>
      {menu ? <button className="text-button" onClick={() => setMenu(null)}><ArrowLeft size={16} /> All restaurants</button>
        : <form className="search" onSubmit={(event) => { event.preventDefault(); setFilter(query); }}>
          <Search size={19} /><input aria-label="Search dishes" placeholder="Search dishes or cuisines"
            value={query} onChange={(event) => setQuery(event.target.value)} />
          <button className="primary">Search</button>
        </form>}
      {error && <p className="error" role="alert">{error}</p>}
      {!menu && results === null && !error && <p className="hint">Finding open restaurants…</p>}
      {!menu && results?.length === 0 && <p className="hint">No matching dishes. Try a different search.</p>}
      {menu && menu.dishes.length === 0 && <p className="hint">No dishes match your preferences here.</p>}
      {!menu && results?.map((restaurant) => <article className="menu-group" key={restaurant.restaurant_id}>
        <div className="menu-title">
          <div><h2>{restaurant.name}</h2><p>{restaurant.cuisine} <span><Star size={13} /> {restaurant.rating.toFixed(1)}</span></p></div>
          <button className="text-button" onClick={() => choose(restaurant.restaurant_id)}>View menu</button>
        </div>
        {restaurant.matching_dishes.map((item) => <Dish key={item.dish_id} item={item} onAdd={onAdd} />)}
      </article>)}
      {menu && <div className="menu-group">{menu.dishes.map((item) =>
        <Dish key={item.dish_id} item={item} onAdd={onAdd} closed={!menu.is_open} />)}</div>}
    </>}
  </section>;
}

function Dish({ item, onAdd, closed }) {
  return <div className="dish">
    <div><strong>{item.name}</strong><small>{price(item.price)} · {item.eta_minutes} min
      {item.allergens.length > 0 && ' · ' + item.allergens.join(', ').replaceAll('_', ' ')}</small></div>
    <button className="dish-add" disabled={closed}
      onClick={() => onAdd({ dish_id: item.dish_id, quantity: 1, increment: true })}
      aria-label={'Add ' + item.name}><Plus size={16} /> Add</button>
  </div>;
}

const statuses = {
  PLACED: 'Placed', ACCEPTED: 'Accepted', PREPARING: 'Preparing', OUT_FOR_DELIVERY: 'Out for delivery',
  DELIVERED: 'Delivered', CANCELLED: 'Cancelled',
};

export function OrderUpdate({ order, onView }) {
  return <div className="genie-order">
    <div role="status">
      <strong>{order.restaurant_name}</strong>
      <span>{statuses[order.status]}</span>
    </div>
    <button className="text-button" type="button" onClick={onView}>View orders</button>
  </div>;
}

export function Orders({ orders, onCancel, profile, requireAccount }) {
  return <section className="browse">
    <h1>Your orders</h1>
    {orders.length === 0 && <div className="plain-empty">
      <Truck size={31} strokeWidth={1.4} />
      <p>{profile ? 'Orders and live delivery updates will appear here.' : 'Sign in to see your orders.'}</p>
      {!profile && <button className="primary" onClick={requireAccount}>Sign in</button>}
    </div>}
    {orders.map((order) => <article className="menu-group order" key={order.order_id}>
      <div className="menu-title">
        <div><h2>{order.restaurant_name}</h2><p>{order.items.map((item) => `${item.quantity} × ${item.name}`).join(', ')}</p></div>
        <span className="order-status">{statuses[order.status]}</span>
      </div>
      <div className="total"><span>Simulated {order.status === 'CANCELLED' ? 'refund' : 'payment'}</span><strong>{price(order.total)}</strong></div>
      <ol>{order.timeline.map(({ status, at }) => <li key={status}>
        <span>{statuses[status]}</span><time dateTime={at}>{new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</time>
      </li>)}</ol>
      {order.can_cancel && <button className="text-button" onClick={() => onCancel(order.order_id)}>Cancel order</button>}
    </article>)}
  </section>;
}
