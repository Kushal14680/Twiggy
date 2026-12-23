import { useEffect, useState } from 'react';
import { LocateFixed, X } from 'lucide-react';
import { api } from './api';

export const cities = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'];
const allergenOptions = ['peanut', 'tree_nut', 'dairy', 'gluten', 'egg', 'soy', 'shellfish', 'fish', 'sesame'];
export const dietName = { nonveg: 'All diets', veg: 'Vegetarian', egg: 'Egg & vegetarian', jain: 'Jain' };
const blank = {
  name: '', email: '', password: '', city: 'Bengaluru', diet: 'nonveg',
  allergens: [], budget: '', address: '', lat: '', lng: '',
};

export default function Account({ mode: initialMode, profile, hasCart, onClose, onSaved, onLogout }) {
  const [mode, setMode] = useState(initialMode);
  const [form, setForm] = useState({ ...blank, ...profile });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [token, setToken] = useState('');

  useEffect(() => {
    const listener = (event) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', listener);
    return () => window.removeEventListener('keydown', listener);
  }, [onClose]);

  function change(event) {
    const { name, value } = event.target;
    setForm((current) => ({
      ...current, [name]: value, ...(name === 'city' ? { address: '', lat: '', lng: '' } : {}),
    }));
  }

  function setPin() {
    if (!navigator.geolocation) return setError('Location is unavailable. You can enter a pin manually.');
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => setForm((current) => ({
        ...current, lat: coords.latitude.toFixed(6), lng: coords.longitude.toFixed(6),
      })),
      () => setError('Location permission was unavailable. You can enter a pin manually.'),
      { timeout: 7000 },
    );
  }

  async function save(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    const { email, password, ...preferences } = form;
    for (const key of ['budget', 'lat', 'lng']) {
      preferences[key] = preferences[key] === '' || preferences[key] == null ? null : Number(preferences[key]);
    }
    preferences.address ||= null;
    try {
      if (mode === 'login') onSaved(await api('/auth/login', { method: 'POST', body: { email, password } }));
      if (mode === 'signup') {
        onSaved(await api('/auth/signup', { method: 'POST', body: { ...preferences, email, password } }));
      }
      if (mode === 'profile') onSaved(await api('/profile', { method: 'PUT', body: preferences }));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function createToken() {
    setError('');
    try {
      setToken((await api('/auth/mcp-token', { method: 'POST' })).token);
    } catch (failure) {
      setError(failure.message);
    }
  }

  async function revokeTokens() {
    setError('');
    try {
      await api('/auth/mcp-token', { method: 'DELETE' });
      setToken('');
    } catch (failure) {
      setError(failure.message);
    }
  }

  return (
    <div className="modal-shade" onClick={onClose}>
      <section className="modal" role="dialog" aria-modal="true" aria-labelledby="account-heading"
        onClick={(event) => event.stopPropagation()}>
        <button className="icon-button dismiss" type="button" onClick={onClose} aria-label="Close account">
          <X size={19} />
        </button>
        <h2 id="account-heading">{{ profile: 'Your profile', signup: 'Create a Twiggy account', login: 'Welcome back' }[mode]}</h2>
        <form onSubmit={save} className="account-form">
          {mode !== 'login' && <label>Name<input autoFocus name="name" value={form.name} onChange={change} required /></label>}
          {mode !== 'profile' && <>
            <label>Email<input autoFocus={mode === 'login'} name="email" type="email" autoComplete="email"
              value={form.email} onChange={change} required /></label>
            <label>Password<input name="password" type="password" minLength={mode === 'signup' ? 10 : 1}
              autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
              value={form.password} onChange={change} required /></label>
          </>}
          {mode !== 'login' && <>
            <div className="form-grid">
              <label>Delivery city<select aria-label="Delivery city" name="city" value={form.city} onChange={change}>
                {cities.map((city) => <option key={city}>{city}</option>)}
              </select></label>
              <label>Diet<select aria-label="Diet" name="diet" value={form.diet} onChange={change}>
                {Object.entries(dietName).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select></label>
            </div>
            <fieldset><legend>Avoid allergens</legend>
              <div className="choices">{allergenOptions.map((name) => <label key={name}>
                <input type="checkbox" checked={form.allergens.includes(name)} onChange={(event) => {
                  setForm((current) => ({ ...current, allergens: event.target.checked
                    ? [...current.allergens, name] : current.allergens.filter((item) => item !== name) }));
                }} />
                {name.replace('_', ' ')}
              </label>)}</div>
            </fieldset>
            <label>Saved budget (₹)<input name="budget" type="number" min="1" max="1000000"
              value={form.budget ?? ''} onChange={change} placeholder="Optional" /></label>
            {hasCart && profile && form.city !== profile.city &&
              <p className="hint">Changing city clears a cart from another city.</p>}
            <label>Saved address<input name="address" value={form.address ?? ''} onChange={change} /></label>
            <div className="form-grid">
              <label>Latitude<input name="lat" value={form.lat ?? ''} type="number" step="any" min="-90" max="90" onChange={change} /></label>
              <label>Longitude<input name="lng" value={form.lng ?? ''} type="number" step="any" min="-180" max="180" onChange={change} /></label>
            </div>
            <button type="button" className="text-button" onClick={setPin}><LocateFixed size={15} /> Use current location</button>
          </>}
          {error && <p className="error" role="alert">{error}</p>}
          <button className="primary" disabled={busy}>{mode === 'profile' ? 'Save profile' : mode === 'signup' ? 'Create account' : 'Sign in'}</button>
        </form>
        {mode === 'profile' ? <div className="account-actions">
          <details>
            <summary>MCP access</summary>
            <button className="text-button" onClick={createToken}>Create bearer token</button>
            <button className="text-button" onClick={revokeTokens}>Revoke all bearer tokens</button>
            {token && <label>Bearer token<input readOnly value={token} onFocus={(event) => event.target.select()} /></label>}
          </details>
          <button className="text-button" onClick={onLogout}>Sign out</button>
        </div> : <button className="text-button account-switch" onClick={() => {
          setMode(mode === 'login' ? 'signup' : 'login');
          setError('');
        }}>{mode === 'login' ? 'Create an account' : 'Already have an account? Sign in'}</button>}
      </section>
    </div>
  );
}
