import { useEffect, useRef, useState } from 'react';
import { NavLink, Outlet, useNavigate } from 'react-router-dom';
import { logoutUser } from '../services/authService';
import { useAuth } from '../context/AuthContext';
import { useLanguage } from '../context/LanguageContext';
import CodeGuardLogo from './CodeGuardLogo';
import '../styles/Layout.css';

const navItems = [
  { to: '/dashboard', key: 'dashboard', icon: 'bi-speedometer2', roles: ['developer', 'reviewer', 'admin'] },
  { to: '/review', key: 'codeReview', icon: 'bi-code-slash', roles: ['developer', 'admin'] },
  { to: '/autofix', key: 'autoFix', icon: 'bi-magic', roles: ['developer', 'admin'] },
  { to: '/history', key: 'reviewHistory', icon: 'bi-clock-history', roles: ['developer', 'reviewer', 'admin'] },
  { to: '/recently-deleted', key: 'recentlyDeleted', icon: 'bi-trash3', roles: ['developer', 'admin'] },
  { to: '/project-history', key: 'projectHistory', icon: 'bi-folder2-open', roles: ['developer', 'admin'] },
  { to: '/standards', key: 'teamStandards', icon: 'bi-shield-check', roles: ['reviewer', 'admin'] },
  { to: '/bug-measurement', key: 'bugMeasurement', icon: 'bi-clipboard-data', roles: ['reviewer', 'admin'] },
  { to: '/audit-logs', key: 'auditLogs', icon: 'bi-shield-lock', roles: ['admin'] },
];

const onboardingKeys = [
  ['Welcome to CodeGuard AI', 'Your dashboard gives you a quick overview of code quality, recent reviews and project activity.'],
  ['Upload instructions', 'Choose or upload a project and select the source files you want CodeGuard AI to inspect.'],
  ['Code Review', 'Run a review to analyze correctness, security, maintainability and coding style.'],
  ['Review Results', 'Review findings by severity, read recommendations and inspect the relevant code lines before making changes.'],
  ['Review History', 'Use review history to revisit results. Explore AutoFix, team standards and project history when available to your role.'],
];

export default function Layout() {
  const navigate = useNavigate();
  const { currentUser, role } = useAuth();
  const { language, changeLanguage, t } = useLanguage();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [voiceEnabled, setVoiceEnabled] = useState(() => localStorage.getItem('cg-voice') === 'true');
  const [soundEnabled, setSoundEnabled] = useState(() => localStorage.getItem('cg-sound') === 'true');
  const [onboardingOpen, setOnboardingOpen] = useState(() => localStorage.getItem('cg-onboarding-done') !== 'true');
  const [step, setStep] = useState(0);
  const spoken = useRef(new Set());

  async function handleLogout() {
    try { await logoutUser(); } finally { navigate('/login', { replace: true }); }
  }

  useEffect(() => {
    const announce = (message, severity, id) => {
      if (!message || spoken.current.has(id)) return;
      spoken.current.add(id);
      if (spoken.current.size > 80) spoken.current.clear();
      if (voiceEnabled && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel();
        const utterance = new SpeechSynthesisUtterance(message);
        utterance.lang = language === 'te' ? 'te-IN' : language === 'hi' ? 'hi-IN' : 'en-US';
        window.speechSynthesis.speak(utterance);
      }
      if (soundEnabled && severity && severity !== 'info') {
        try {
          const AudioContextClass = window.AudioContext || window.webkitAudioContext;
          if (AudioContextClass) {
            const audio = new AudioContextClass();
            const oscillator = audio.createOscillator();
            const gain = audio.createGain();
            oscillator.connect(gain); gain.connect(audio.destination);
            oscillator.frequency.value = severity === 'critical' ? 880 : 620;
            gain.gain.value = 0.035;
            oscillator.start();
            oscillator.stop(audio.currentTime + 0.12);
            oscillator.onended = () => audio.close();
          }
        } catch { /* Sound is optional; visible alert remains available. */ }
      }
    };
    const scan = (node) => {
      if (!(node instanceof Element)) return;
      const alerts = [];
      if (node.matches('[role="alert"],.alert')) alerts.push(node);
      alerts.push(...node.querySelectorAll('[role="alert"],.alert'));
      alerts.forEach((el) => {
        const message = el.innerText?.trim();
        const classes = el.className || '';
        const severity = /danger/.test(classes) ? 'critical' : /warning/.test(classes) ? 'high' : /success/.test(classes) ? 'info' : 'medium';
        if (message) announce(message, severity, `${severity}:${message}`);
        el.setAttribute('aria-live', severity === 'critical' || severity === 'high' ? 'assertive' : 'polite');
        el.setAttribute('aria-atomic', 'true');
      });
    };
    scan(document.body);
    const observer = new MutationObserver(records => records.forEach(record => {
      record.addedNodes.forEach(scan);
      if (record.type === 'characterData' && record.target.parentElement) scan(record.target.parentElement);
    }));
    observer.observe(document.body, { subtree: true, childList: true, characterData: true });
    return () => observer.disconnect();
  }, [voiceEnabled, soundEnabled, language]);

  const finishOnboarding = () => {
    localStorage.setItem('cg-onboarding-done', 'true');
    setOnboardingOpen(false);
    setStep(0);
  };
  const visibleItems = navItems.filter(item => item.roles.includes(role));

  return (
    <div className="app-shell d-flex">
      <button className="mobile-nav-toggle btn btn-primary" type="button"
        aria-label={t(mobileOpen ? 'Close navigation' : 'Open navigation')}
        aria-expanded={mobileOpen} onClick={() => setMobileOpen(v => !v)}>
        <i className={`bi ${mobileOpen ? 'bi-x-lg' : 'bi-list'}`} aria-hidden="true" />
      </button>
      {mobileOpen && <button className="sidebar-backdrop" aria-label={t('Close navigation')} onClick={() => setMobileOpen(false)} />}
      <aside className={`sidebar d-flex flex-column${mobileOpen ? ' sidebar-open' : ''}`} aria-label={t('Navigation')}>
        <div className="sidebar-brand px-4 py-4">
          <span className="me-2 d-inline-flex"><CodeGuardLogo /></span>
          <span className="sidebar-brand-text">CodeGuard AI</span>
        </div>
        <div className="px-3 mb-2">
          <label htmlFor="cg-language" className="text-white small mb-1">{t('language')}</label>
          <select id="cg-language" className="form-select form-select-sm" value={language}
            onChange={e => changeLanguage(e.target.value)} aria-label={t('language')}>
            <option value="en">English</option><option value="te">తెలుగు</option><option value="hi">हिन्दी</option>
          </select>
        </div>
        <nav className="flex-grow-1 px-3 mt-2">
          {visibleItems.map(({ to, key, icon }) => (
            <NavLink key={to} to={to} onClick={() => setMobileOpen(false)}
              className={({ isActive }) => `sidebar-link d-flex align-items-center gap-3 px-3 py-2 mb-1 rounded${isActive ? ' active' : ''}`}>
              <i className={`bi ${icon}`} aria-hidden="true" /><span>{t(key)}</span>
            </NavLink>
          ))}
        </nav>
        <div className="px-3 pb-4">
          <div className="sidebar-settings small mb-2">
            <label className="d-flex align-items-center gap-2 mb-2">
              <input type="checkbox" checked={voiceEnabled} onChange={e => {setVoiceEnabled(e.target.checked);localStorage.setItem('cg-voice',String(e.target.checked));}} />
              {t('Enable voice announcements')}
            </label>
            <label className="d-flex align-items-center gap-2 mb-2">
              <input type="checkbox" checked={soundEnabled} onChange={e => {setSoundEnabled(e.target.checked);localStorage.setItem('cg-sound',String(e.target.checked));}} />
              {t('Enable alert sounds')}
            </label>
            <button className="btn btn-sm btn-outline-light w-100 mb-2" onClick={() => {setStep(0);setOnboardingOpen(true);}}>
              <i className="bi bi-question-circle me-2" aria-hidden="true" />{t('Replay onboarding')}
            </button>
          </div>
          {currentUser && <div className="sidebar-user px-3 py-2 mb-2 rounded">
            <div className="d-flex align-items-center gap-2">
              <span className="sidebar-avatar d-flex align-items-center justify-content-center rounded-circle flex-shrink-0">
                {(currentUser.displayName?.[0] ?? currentUser.email?.[0] ?? 'U').toUpperCase()}
              </span>
              <div className="overflow-hidden">
                <div className="small fw-medium text-truncate" style={{ color: '#f1f5f9' }}>{currentUser.displayName ?? currentUser.email ?? 'User'}</div>
                <small className="text-secondary text-capitalize">{t(role) || role || t('noRole')}</small>
              </div>
            </div>
          </div>}
          <button onClick={handleLogout} className="sidebar-link sidebar-logout d-flex align-items-center gap-3 px-3 py-2 rounded w-100 border-0 bg-transparent">
            <i className="bi bi-box-arrow-left" aria-hidden="true" /><span>{t('logout')}</span>
          </button>
        </div>
      </aside>
      <main className="main-content flex-grow-1 overflow-auto"><Outlet /></main>

      {onboardingOpen && <div className="cg-onboarding-backdrop" role="dialog" aria-modal="true" aria-labelledby="cg-onboarding-title">
        <section className="cg-onboarding card shadow-lg" role="document">
          <div className="card-body p-4">
            <div className="d-flex justify-content-between align-items-center mb-3">
              <span className="small text-secondary">{t('Step')} {step + 1} {t('of')} 5</span>
              <button type="button" className="btn-close" aria-label={t('Skip')} onClick={finishOnboarding} />
            </div>
            <div className="progress mb-4" style={{height:5}}><div className="progress-bar" style={{width:`${(step+1)*20}%`}} /></div>
            <h2 id="cg-onboarding-title" className="h5 fw-bold">{t(onboardingKeys[step][0])}</h2>
            <p className="text-secondary mb-4">{t(onboardingKeys[step][1])}</p>
            <div className="d-flex flex-wrap justify-content-between gap-2">
              <button className="btn btn-outline-secondary" onClick={() => step === 0 ? finishOnboarding() : setStep(v => v-1)}>{step === 0 ? t('Skip') : t('Back')}</button>
              <button className="btn btn-primary" onClick={() => step === 4 ? finishOnboarding() : setStep(v => v+1)}>{step === 4 ? t('Finish') : t('Next')}</button>
            </div>
          </div>
        </section>
      </div>}
    </div>
  );
}
