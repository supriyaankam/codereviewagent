import { createContext, useContext, useEffect, useState } from 'react';

const LanguageContext = createContext();

const translations = {
  en: {
    language: 'Language',
    dashboard: 'Dashboard',
    codeReview: 'Code Review',
    autoFix: 'Auto-Fix',
    reviewHistory: 'Review History',
    recentlyDeleted: 'Recently Deleted',
    projectHistory: 'Project History',
    teamStandards: 'Team Standards',
    bugMeasurement: 'Bug Measurement',
    auditLogs: 'Audit Logs',
    logout: 'Logout',
    overview: 'Overview of your code review activity.',
    refresh: 'Refresh',
    totalReviews: 'Total Reviews',
    allReviews: 'All-time reviews submitted',
    averageScore: 'Average Quality Score',
    scoredReviews: 'scored reviews',
    issuesFound: 'Issues Found',
    totalIssues: 'Total issues detected',
    unavailable: 'Unavailable for some older reviews',
    criticalIssues: 'Critical Issues',
    highSeverity: 'High-severity findings',
    teamStandardsCount: 'Team Standards',
    enabled: 'enabled',
    disabled: 'disabled',
    teamViolations: 'Team Violations',
    teamFindings: 'Findings tied to enabled team standards',
    accepted: 'Accepted Suggestions',
    actedOn: 'Suggestions acted on',
    rejected: 'Rejected Suggestions',
    dismissed: 'Suggestions dismissed',
    repositoryQuality: 'Repository Quality Overview',
    last30Days: 'Saved uploaded-project analysis history - Last 30 days',
    issuesLast30: 'Issues in last 30 days',
    projectsAnalyzed: 'Projects analyzed',
    hotspotFiles: 'Hotspot files',
    dailyTrend: 'Daily issue trend',
    date: 'Date',
    issues: 'Issues',
    noAnalysis: 'No saved analysis data for this period.',
    topHotspots: 'Top 5 hotspot files',
    noHotspots: 'No hotspot data available yet.',
    analysisNote: 'Based on saved uploaded-project analyses. Results are limited to the latest 50 projects and 50 analysis runs per project.',
    recentReviews: 'Recent Reviews',
    loading: 'Loading...',
    noReviews: 'No reviews yet.',
    startFirst: 'Start your first review',
    project: 'Project',
    reviewLanguage: 'Language',
    risk: 'Risk',
    compliance: 'Team Compliance',
    newReview: 'New Review',
    quickActions: 'Quick actions',
    viewHistory: 'View History',
    signInStats: 'Sign in to see your personal review statistics.',
    dashboardError: 'Could not load dashboard. Is the backend running?',
    accountWarning: 'Your account was created, but some profile details could not be saved.',
    compliant: 'Compliant',
    noRole: 'No role',
    user: 'User'
  },

  te: {
    language: 'భాష',
    dashboard: 'డాష్‌బోర్డ్',
    codeReview: 'కోడ్ సమీక్ష',
    autoFix: 'ఆటో ఫిక్స్',
    reviewHistory: 'సమీక్ష చరిత్ర',
    recentlyDeleted: 'ఇటీవల తొలగించినవి',
    projectHistory: 'ప్రాజెక్ట్ చరిత్ర',
    teamStandards: 'టీమ్ ప్రమాణాలు',
    bugMeasurement: 'బగ్ కొలత',
    auditLogs: 'ఆడిట్ లాగ్స్',
    logout: 'లాగ్అవుట్',
    overview: 'మీ కోడ్ సమీక్ష కార్యకలాపాల వివరాలు.',
    refresh: 'రిఫ్రెష్',
    totalReviews: 'మొత్తం సమీక్షలు',
    allReviews: 'ఇప్పటివరకు సమర్పించిన సమీక్షలు',
    averageScore: 'సగటు నాణ్యత స్కోరు',
    scoredReviews: 'స్కోరు పొందిన సమీక్షలు',
    issuesFound: 'కనుగొన్న సమస్యలు',
    totalIssues: 'గుర్తించిన మొత్తం సమస్యలు',
    unavailable: 'కొన్ని పాత సమీక్షలకు అందుబాటులో లేదు',
    criticalIssues: 'తీవ్రమైన సమస్యలు',
    highSeverity: 'అధిక తీవ్రత కలిగిన సమస్యలు',
    teamStandardsCount: 'టీమ్ ప్రమాణాలు',
    enabled: 'ప్రారంభించబడినవి',
    disabled: 'నిలిపివేయబడినవి',
    teamViolations: 'టీమ్ ఉల్లంఘనలు',
    teamFindings: 'ప్రారంభించిన టీమ్ ప్రమాణాలకు సంబంధించిన సమస్యలు',
    accepted: 'ఆమోదించిన సూచనలు',
    actedOn: 'చర్య తీసుకున్న సూచనలు',
    rejected: 'తిరస్కరించిన సూచనలు',
    dismissed: 'తిరస్కరించిన సూచనలు',
    repositoryQuality: 'రిపోజిటరీ నాణ్యత వివరాలు',
    last30Days: 'అప్‌లోడ్ చేసిన ప్రాజెక్టుల విశ్లేషణ - గత 30 రోజులు',
    issuesLast30: 'గత 30 రోజుల సమస్యలు',
    projectsAnalyzed: 'విశ్లేషించిన ప్రాజెక్టులు',
    hotspotFiles: 'ఎక్కువ సమస్యలున్న ఫైళ్లు',
    dailyTrend: 'రోజువారీ సమస్యల వివరాలు',
    date: 'తేదీ',
    issues: 'సమస్యలు',
    noAnalysis: 'ఈ కాలానికి సేవ్ చేసిన విశ్లేషణ లేదు.',
    topHotspots: 'ముఖ్యమైన 5 సమస్యల ఫైళ్లు',
    noHotspots: 'ఇంకా సమస్యల ఫైళ్ల సమాచారం లేదు.',
    analysisNote: 'సేవ్ చేసిన ప్రాజెక్ట్ విశ్లేషణల ఆధారంగా.',
    recentReviews: 'ఇటీవలి సమీక్షలు',
    loading: 'లోడ్ అవుతోంది...',
    noReviews: 'ఇంకా సమీక్షలు లేవు.',
    startFirst: 'మీ మొదటి సమీక్ష ప్రారంభించండి',
    project: 'ప్రాజెక్ట్',
    reviewLanguage: 'భాష',
    risk: 'ప్రమాద స్థాయి',
    compliance: 'టీమ్ అనుసరణ',
    newReview: 'కొత్త సమీక్ష',
    quickActions: 'త్వరిత చర్యలు',
    viewHistory: 'చరిత్ర చూడండి',
    signInStats: 'మీ సమీక్ష గణాంకాలను చూడటానికి సైన్ ఇన్ చేయండి.',
    dashboardError: 'డాష్‌బోర్డ్ లోడ్ కాలేదు. బ్యాకెండ్ నడుస్తోందో చూడండి.',
    accountWarning: 'మీ ఖాతా సృష్టించబడింది, కానీ కొన్ని ప్రొఫైల్ వివరాలు సేవ్ కాలేదు.',
    compliant: 'అనుసరిస్తోంది',
    noRole: 'పాత్ర లేదు',
    user: 'వినియోగదారు'
  },

  hi: {
    language: 'भाषा',
    dashboard: 'डैशबोर्ड',
    codeReview: 'कोड समीक्षा',
    autoFix: 'ऑटो फिक्स',
    reviewHistory: 'समीक्षा इतिहास',
    recentlyDeleted: 'हाल ही में हटाए गए',
    projectHistory: 'प्रोजेक्ट इतिहास',
    teamStandards: 'टीम मानक',
    bugMeasurement: 'बग मापन',
    auditLogs: 'ऑडिट लॉग',
    logout: 'लॉगआउट',
    overview: 'आपकी कोड समीक्षा गतिविधियों का विवरण।',
    refresh: 'रीफ्रेश करें',
    totalReviews: 'कुल समीक्षाएँ',
    allReviews: 'अब तक जमा की गई समीक्षाएँ',
    averageScore: 'औसत गुणवत्ता स्कोर',
    scoredReviews: 'स्कोर वाली समीक्षाएँ',
    issuesFound: 'मिली हुई समस्याएँ',
    totalIssues: 'पहचानी गई कुल समस्याएँ',
    unavailable: 'कुछ पुरानी समीक्षाओं के लिए उपलब्ध नहीं',
    criticalIssues: 'गंभीर समस्याएँ',
    highSeverity: 'उच्च गंभीरता वाली समस्याएँ',
    teamStandardsCount: 'टीम मानक',
    enabled: 'सक्रिय',
    disabled: 'निष्क्रिय',
    teamViolations: 'टीम उल्लंघन',
    teamFindings: 'सक्रिय टीम मानकों से जुड़ी समस्याएँ',
    accepted: 'स्वीकृत सुझाव',
    actedOn: 'जिन सुझावों पर कार्रवाई हुई',
    rejected: 'अस्वीकृत सुझाव',
    dismissed: 'खारिज किए गए सुझाव',
    repositoryQuality: 'रिपॉजिटरी गुणवत्ता विवरण',
    last30Days: 'अपलोड किए गए प्रोजेक्ट का विश्लेषण - पिछले 30 दिन',
    issuesLast30: 'पिछले 30 दिनों की समस्याएँ',
    projectsAnalyzed: 'विश्लेषित प्रोजेक्ट',
    hotspotFiles: 'अधिक समस्याओं वाली फाइलें',
    dailyTrend: 'दैनिक समस्या विवरण',
    date: 'तारीख',
    issues: 'समस्याएँ',
    noAnalysis: 'इस अवधि के लिए कोई सहेजा गया विश्लेषण नहीं है।',
    topHotspots: 'शीर्ष 5 समस्या वाली फाइलें',
    noHotspots: 'अभी कोई समस्या वाली फाइल उपलब्ध नहीं है।',
    analysisNote: 'सहेजे गए प्रोजेक्ट विश्लेषणों पर आधारित।',
    recentReviews: 'हाल की समीक्षाएँ',
    loading: 'लोड हो रहा है...',
    noReviews: 'अभी कोई समीक्षा नहीं है।',
    startFirst: 'अपनी पहली समीक्षा शुरू करें',
    project: 'प्रोजेक्ट',
    reviewLanguage: 'भाषा',
    risk: 'जोखिम',
    compliance: 'टीम अनुपालन',
    newReview: 'नई समीक्षा',
    quickActions: 'त्वरित कार्रवाइयाँ',
    viewHistory: 'इतिहास देखें',
    signInStats: 'अपने समीक्षा आँकड़े देखने के लिए साइन इन करें।',
    dashboardError: 'डैशबोर्ड लोड नहीं हुआ। बैकएंड चालू है या नहीं जाँचें।',
    accountWarning: 'आपका खाता बन गया, लेकिन कुछ प्रोफ़ाइल विवरण सहेजे नहीं जा सके।',
    compliant: 'अनुपालन',
    noRole: 'कोई भूमिका नहीं',
    user: 'उपयोगकर्ता'
  }
};

// Existing page-wide translations.
const ORIGINAL_TEXT = new WeakMap();
const ORIGINAL_ATTRIBUTES = new WeakMap();

const PAGE_TEXT = {
  'Security Audit Logs': ['భద్రతా ఆడిట్ లాగ్‌లు', 'सुरक्षा ऑडिट लॉग'],
  'View recorded security and account activities.': ['నమోదైన భద్రత మరియు ఖాతా కార్యకలాపాలను చూడండి.', 'रिकॉर्ड की गई सुरक्षा और खाता गतिविधियाँ देखें।'],
  'Refresh': ['రిఫ్రెష్', 'रीफ़्रेश'],
  'Loading audit logs...': ['ఆడిట్ లాగ్‌లు లోడ్ అవుతున్నాయి...', 'ऑडिट लॉग लोड हो रहे हैं...'],
  'User ID': ['వినియోగదారు ID', 'उपयोगकर्ता ID'],
  'Action': ['చర్య', 'कार्रवाई'],
  'Endpoint': ['ఎండ్‌పాయింట్', 'एंडपॉइंट'],
  'Timestamp': ['సమయ ముద్ర', 'समय-मुद्रा'],
  'No audit logs found.': ['ఆడిట్ లాగ్‌లు కనుగొనబడలేదు.', 'कोई ऑडिट लॉग नहीं मिला।'],
  'Bug Measurement': ['బగ్ కొలత', 'बग मापन'],
  'Measure CodeGuard detection performance using controlled benchmark tests.': ['నియంత్రిత బెంచ్‌మార్క్ పరీక్షలతో CodeGuard గుర్తింపు పనితీరును కొలవండి.', 'नियंत्रित बेंचमार्क परीक्षणों से CodeGuard की पहचान क्षमता मापें।'],
  'Static Evaluation Results': ['స్టాటిక్ మూల్యాంకన ఫలితాలు', 'स्थिर मूल्यांकन परिणाम'],
  'No static evaluation results yet': ['ఇంకా స్టాటిక్ మూల్యాంకన ఫలితాలు లేవు', 'अभी तक स्थिर मूल्यांकन परिणाम नहीं हैं'],
  'Select Run Evaluation to execute the static evaluation.': ['స్టాటిక్ మూల్యాంకనాన్ని అమలు చేయడానికి Run Evaluation ఎంచుకోండి.', 'स्थिर मूल्यांकन चलाने के लिए Run Evaluation चुनें।'],
  'Evaluation Summary': ['మూల్యాంకన సారాంశం', 'मूल्यांकन सारांश'],
  'Evaluation type: Controlled static evaluation': ['మూల్యాంకన రకం: నియంత్రిత స్టాటిక్ మూల్యాంకనం', 'मूल्यांकन प्रकार: नियंत्रित स्थिर मूल्यांकन'],
  'Detailed Static Test Report': ['వివరణాత్మక స్టాటిక్ పరీక్ష నివేదిక', 'विस्तृत स्थिर परीक्षण रिपोर्ट'],
  'Loading benchmark results...': ['బెంచ్‌మార్క్ ఫలితాలు లోడ్ అవుతున్నాయి...', 'बेंचमार्क परिणाम लोड हो रहे हैं...'],
  'R2 AI Benchmark Results': ['R2 AI బెంచ్‌మార్క్ ఫలితాలు', 'R2 AI बेंचमार्क परिणाम'],
  'Click Run Evaluation to load the saved R2 benchmark report.': ['సేవ్ చేసిన R2 బెంచ్‌మార్క్ నివేదికను లోడ్ చేయడానికి Run Evaluation క్లిక్ చేయండి.', 'सहेजी गई R2 बेंचमार्क रिपोर्ट लोड करने के लिए Run Evaluation क्लिक करें।'],
  'Detection and False Positive Comparison': ['గుర్తింపు మరియు తప్పుడు పాజిటివ్ పోలిక', 'पहचान और गलत पॉज़िटिव तुलना'],
  'Project History': ['ప్రాజెక్ట్ చరిత్ర', 'प्रोजेक्ट इतिहास'],
  'Reopen saved project analyses and findings.': ['సేవ్ చేసిన ప్రాజెక్ట్ విశ్లేషణలు మరియు ఫలితాలను మళ్లీ తెరవండి.', 'सहेजे गए प्रोजेक्ट विश्लेषण और निष्कर्ष फिर से खोलें।'],
  'Back to projects': ['ప్రాజెక్ట్‌లకు తిరిగి వెళ్లండి', 'प्रोजेक्ट पर वापस जाएँ'],
  'Loading…': ['లోడ్ అవుతోంది…', 'लोड हो रहा है…'],
  'Project': ['ప్రాజెక్ట్', 'प्रोजेक्ट'],
  'Uploaded': ['అప్‌లోడ్ చేసినది', 'अपलोड किया गया'],
  'Files': ['ఫైళ్లు', 'फ़ाइलें'],
  'Analysis status': ['విశ్లేషణ స్థితి', 'विश्लेषण स्थिति'],
  'Issues': ['సమస్యలు', 'समस्याएँ'],
  'View analyses': ['విశ్లేషణలను చూడండి', 'विश्लेषण देखें'],
  'Recently Deleted': ['ఇటీవల తొలగించినవి', 'हाल ही में हटाए गए'],
  'Deleted reviews are available to restore for 30 days.': ['తొలగించిన సమీక్షలను 30 రోజుల వరకు పునరుద్ధరించవచ్చు.', 'हटाई गई समीक्षाएँ 30 दिनों तक पुनर्स्थापित की जा सकती हैं।'],
  'View Review History': ['సమీక్ష చరిత్రను చూడండి', 'समीक्षा इतिहास देखें'],
  'Sign in to view Recently Deleted': ['ఇటీవల తొలగించినవిని చూడటానికి సైన్ ఇన్ చేయండి', 'हाल ही में हटाए गए देखने के लिए साइन इन करें'],
  'Loading Recently Deleted…': ['ఇటీవల తొలగించినవి లోడ్ అవుతున్నాయి…', 'हाल ही में हटाए गए लोड हो रहे हैं…'],
  'Trash is empty': ['ట్రాష్ ఖాళీగా ఉంది', 'ट्रैश खाली है'],
  'Reviews you delete will appear here for 30 days.': ['మీరు తొలగించే సమీక్షలు 30 రోజుల పాటు ఇక్కడ కనిపిస్తాయి.', 'आपके द्वारा हटाई गई समीक्षाएँ 30 दिनों तक यहाँ दिखाई देंगी।'],
  'Language': ['భాష', 'भाषा'],
  'Risk': ['ప్రమాదం', 'जोखिम'],
  'Status': ['స్థితి', 'स्थिति'],
  'Date': ['తేదీ', 'तारीख'],
  'Summary': ['సారాంశం', 'सारांश'],
  'Review History': ['సమీక్ష చరిత్ర', 'समीक्षा इतिहास'],
  'All past code reviews for your team, in one place.': ['మీ బృందం యొక్క అన్ని పాత కోడ్ సమీక్షలు ఒకే చోట.', 'आपकी टीम की सभी पुरानी कोड समीक्षाएँ एक ही जगह।'],
  'Sign in to see your history': ['మీ చరిత్రను చూడటానికి సైన్ ఇన్ చేయండి', 'अपना इतिहास देखने के लिए साइन इन करें'],
  'Your review history is linked to your account.': ['మీ సమీక్ష చరిత్ర మీ ఖాతాకు అనుసంధానించబడింది.', 'आपका समीक्षा इतिहास आपके खाते से जुड़ा है।'],
  'No reviews yet': ['ఇంకా సమీక్షలు లేవు', 'अभी तक कोई समीक्षा नहीं'],
  'Start your first review': ['మీ మొదటి సమీక్షను ప్రారంభించండి', 'अपनी पहली समीक्षा शुरू करें'],
  'Team Standards': ['బృంద ప్రమాణాలు', 'टीम मानक'],
  'Coding conventions your AI reviewer will check against.': ['మీ AI సమీక్షకుడు తనిఖీ చేసే కోడింగ్ నియమాలు.', 'कोडिंग नियम जिनके आधार पर आपका AI समीक्षक जाँच करेगा।'],
  'Add Standard': ['ప్రమాణాన్ని జోడించండి', 'मानक जोड़ें'],
  'No standards yet': ['ఇంకా ప్రమాణాలు లేవు', 'अभी तक कोई मानक नहीं'],
  'Add your first standard': ['మీ మొదటి ప్రమాణాన్ని జోడించండి', 'अपना पहला मानक जोड़ें'],
  'Welcome': ['స్వాగతం', 'स्वागत है'],
  'Sign in to Code Review Agent': ['Code Review Agent‌కు సైన్ ఇన్ చేయండి', 'Code Review Agent में साइन इन करें'],
  'Email address': ['ఇమెయిల్ చిరునామా', 'ईमेल पता'],
  'Password': ['పాస్‌వర్డ్', 'पासवर्ड'],
  'Signing in…': ['సైన్ ఇన్ అవుతోంది…', 'साइन इन हो रहा है…'],
  'Register': ['నమోదు', 'रजिस्टर करें'],
  'Create an account': ['ఖాతాను సృష్టించండి', 'खाता बनाएँ'],
  'Get started with Code Review Agent': ['Code Review Agent‌తో ప్రారంభించండి', 'Code Review Agent के साथ शुरुआत करें'],
  'Full name': ['పూర్తి పేరు', 'पूरा नाम'],
  'Confirm password': ['పాస్‌వర్డ్‌ను నిర్ధారించండి', 'पासवर्ड की पुष्टि करें'],
  'Creating account…': ['ఖాతా సృష్టించబడుతోంది…', 'खाता बनाया जा रहा है…'],
  'Sign in': ['సైన్ ఇన్', 'साइन इन करें'],
  'Tips': ['చిట్కాలు', 'सुझाव'],
  'Project name': ['ప్రాజెక్ట్ పేరు', 'प्रोजेक्ट का नाम'],
  'Select a language...': ['భాషను ఎంచుకోండి...', 'भाषा चुनें...'],
  'Code': ['కోడ్', 'कोड'],
  'Review Code': ['కోడ్‌ను సమీక్షించండి', 'कोड की समीक्षा करें'],
  'Auto-Fix': ['ఆటో ఫిక్స్', 'ऑटो-फिक्स'],
  'Upload File / Project': ['ఫైల్ / ప్రాజెక్ట్ అప్‌లోడ్ చేయండి', 'फ़ाइल / प्रोजेक्ट अपलोड करें'],
  'Paste Code Manually': ['కోడ్‌ను మాన్యువల్‌గా పేస్ట్ చేయండి', 'कोड मैन्युअल रूप से पेस्ट करें'],
  'Drop your file here': ['మీ ఫైల్‌ను ఇక్కడ వదలండి', 'अपनी फ़ाइल यहाँ छोड़ें'],
  'or click to browse for a file or ZIP': ['లేదా ఫైల్ లేదా ZIP ఎంచుకోవడానికి క్లిక్ చేయండి', 'या फ़ाइल या ZIP चुनने के लिए क्लिक करें'],
  'Select Project Folder': ['ప్రాజెక్ట్ ఫోల్డర్‌ను ఎంచుకోండి', 'प्रोजेक्ट फ़ोल्डर चुनें'],
  'Analyze & Fix': ['విశ్లేషించి సరిచేయండి', 'विश्लेषण करें और ठीक करें'],
  'Analyzing & Fixing…': ['విశ్లేషించి సరిచేస్తోంది…', 'विश्लेषण और सुधार हो रहा है…'],
  'Project workflow': ['ప్రాజెక్ట్ వర్క్‌ఫ్లో', 'प्रोजेक्ट कार्यप्रवाह'],
  'Project upload status': ['ప్రాజెక్ట్ అప్‌లోడ్ స్థితి', 'प्रोजेक्ट अपलोड स्थिति'],
  'Limits': ['పరిమితులు', 'सीमाएँ'],
  'Step 1 · Upload a project folder or ZIP': ['దశ 1 · ప్రాజెక్ట్ ఫోల్డర్ లేదా ZIP అప్‌లోడ్ చేయండి', 'चरण 1 · प्रोजेक्ट फ़ोल्डर या ZIP अपलोड करें'],
  'Step 2 · View uploaded project': ['దశ 2 · అప్‌లోడ్ చేసిన ప్రాజెక్ట్‌ను చూడండి', 'चरण 2 · अपलोड किया गया प्रोजेक्ट देखें'],
  'Step 3 · Analyze Project': ['దశ 3 · ప్రాజెక్ట్‌ను విశ్లేషించండి', 'चरण 3 · प्रोजेक्ट का विश्लेषण करें'],
  'Step 4 · View analysis results': ['దశ 4 · విశ్లేషణ ఫలితాలను చూడండి', 'चरण 4 · विश्लेषण परिणाम देखें'],
  'Step 5 · Check Quality Score': ['దశ 5 · నాణ్యత స్కోర్‌ను తనిఖీ చేయండి', 'चरण 5 · गुणवत्ता स्कोर जाँचें'],
  'Step 6 · AutoFix Issues': ['దశ 6 · సమస్యలను ఆటో ఫిక్స్ చేయండి', 'चरण 6 · समस्याओं को ऑटो-फिक्स करें'],
  'Step 7 · Review and apply fix': ['దశ 7 · పరిష్కారాన్ని సమీక్షించి వర్తింపజేయండి', 'चरण 7 · सुधार की समीक्षा करें और लागू करें'],
  'Check Quality Score': ['నాణ్యత స్కోర్‌ను తనిఖీ చేయండి', 'गुणवत्ता स्कोर जाँचें'],
  'Calculating score…': ['స్కోర్ లెక్కిస్తోంది…', 'स्कोर की गणना हो रही है…'],
  'Download Fixed Code': ['సరిచేసిన కోడ్‌ను డౌన్‌లోడ్ చేయండి', 'ठीक किया गया कोड डाउनलोड करें'],
  'Save and revalidate': ['సేవ్ చేసి మళ్లీ ధృవీకరించండి', 'सहेजें और फिर से सत्यापित करें'],
  'Cancel': ['రద్దు చేయండి', 'रद्द करें'],
  'Previous': ['మునుపటి', 'पिछला'],
  'Next': ['తదుపరి', 'अगला'],
  'Restore': ['పునరుద్ధరించండి', 'पुनर्स्थापित करें'],
  'Delete permanently': ['శాశ్వతంగా తొలగించండి', 'स्थायी रूप से हटाएँ'],
  'Permanently delete this review?': ['ఈ సమీక్షను శాశ్వతంగా తొలగించాలా?', 'क्या यह समीक्षा स्थायी रूप से हटाएँ?'],
  'This cannot be undone. Associated findings and feedback will remain stored.': ['దీన్ని తిరిగి మార్చలేరు. సంబంధిత ఫలితాలు మరియు అభిప్రాయాలు నిల్వలో ఉంటాయి.', 'इसे वापस नहीं किया जा सकता। संबंधित निष्कर्ष और प्रतिक्रिया संग्रहीत रहेंगे।'],
  'Delete this review?': ['ఈ సమీక్షను తొలగించాలా?', 'क्या यह समीक्षा हटाएँ?'],
  'Actions': ['చర్యలు', 'कार्रवाइयाँ'],
  'No uploaded projects have been saved to Project History.': ['ప్రాజెక్ట్ చరిత్రలో అప్‌లోడ్ చేసిన ప్రాజెక్ట్‌లు సేవ్ కాలేదు.', 'प्रोजेक्ट इतिहास में कोई अपलोड किया गया प्रोजेक्ट सहेजा नहीं गया है।'],
  'No saved analyses for this project.': ['ఈ ప్రాజెక్ట్‌కు సేవ్ చేసిన విశ్లేషణలు లేవు.', 'इस प्रोजेक्ट के लिए कोई सहेजा गया विश्लेषण नहीं है।'],
  'Quality scores': ['నాణ్యత స్కోర్‌లు', 'गुणवत्ता स्कोर'],
  'No findings': ['సమస్యలు లేవు', 'कोई निष्कर्ष नहीं'],
  'No findings for this file.': ['ఈ ఫైల్‌కు సమస్యలు లేవు.', 'इस फ़ाइल के लिए कोई समस्या नहीं मिली।'],
  'Static analysis only': ['స్టాటిక్ విశ్లేషణ మాత్రమే', 'केवल स्थिर विश्लेषण'],
  'Static only': ['స్టాటిక్ మాత్రమే', 'केवल स्थिर'],
  'Generating fix…': ['పరిష్కారం రూపొందిస్తోంది…', 'सुधार तैयार हो रहा है…'],
  'Suggestion rejected.': ['సూచన తిరస్కరించబడింది.', 'सुझाव अस्वीकार किया गया।'],
  'Fix applied to the uploaded project copy. Re-run analysis to confirm the finding is resolved.': ['అప్‌లోడ్ చేసిన ప్రాజెక్ట్ కాపీకి పరిష్కారం వర్తింపజేయబడింది. సమస్య పరిష్కారమైందో నిర్ధారించడానికి మళ్లీ విశ్లేషించండి.', 'अपलोड की गई प्रोजेक्ट कॉपी पर सुधार लागू किया गया। समस्या हल हुई या नहीं, पुष्टि के लिए फिर से विश्लेषण चलाएँ।'],
  'Apply proposed code to editor': ['ప్రతిపాదిత కోడ్‌ను ఎడిటర్‌లో వర్తింపజేయండి', 'प्रस्तावित कोड को एडिटर में लागू करें'],
  'Download Proposed Code': ['ప్రతిపాదిత కోడ్‌ను డౌన్‌లోడ్ చేయండి', 'प्रस्तावित कोड डाउनलोड करें'],
  'Original': ['అసలు', 'मूल'],
  'Proposed Code': ['ప్రతిపాదిత కోడ్', 'प्रस्तावित कोड'],
  'Changes': ['మార్పులు', 'बदलाव'],
  'Accept': ['ఆమోదించండి', 'स्वीकार करें'],
  'Reject': ['తిరస్కరించండి', 'अस्वीकार करें'],
  'Modify': ['సవరించండి', 'बदलें'],
  'Reason': ['కారణం', 'कारण'],
  'Submit feedback': ['అభిప్రాయాన్ని సమర్పించండి', 'प्रतिक्रिया सबमिट करें'],
  'Saving…': ['సేవ్ అవుతోంది…', 'सहेजा जा रहा है…'],
  'Title': ['శీర్షిక', 'शीर्षक'],
  'Description': ['వివరణ', 'विवरण'],
  'Category': ['వర్గం', 'श्रेणी'],
  'Severity': ['తీవ్రత', 'गंभीरता'],
  'Critical': ['అత్యంత తీవ్రమైన', 'गंभीर'],
  'High / Error': ['అధిక / లోపం', 'उच्च / त्रुटि'],
  'Medium / Warning': ['మధ్యస్థ / హెచ్చరిక', 'मध्यम / चेतावनी'],
  'Low / Info': ['తక్కువ / సమాచారం', 'कम / जानकारी'],
  'Recommended solution': ['సిఫార్సు చేసిన పరిష్కారం', 'अनुशंसित समाधान'],
  'Standard enabled': ['ప్రమాణం ప్రారంభించబడింది', 'मानक सक्षम'],
  'Delete this standard?': ['ఈ ప్రమాణాన్ని తొలగించాలా?', 'क्या यह मानक हटाएँ?'],
  'This action cannot be undone.': ['ఈ చర్యను తిరిగి మార్చలేరు.', 'इस कार्रवाई को वापस नहीं किया जा सकता।'],
  'Close': ['మూసివేయండి', 'बंद करें'],
  'Edit': ['సవరించండి', 'संपादित करें'],
  'Delete': ['తొలగించండి', 'हटाएँ'],
  'Paste your code here...': ['మీ కోడ్‌ను ఇక్కడ పేస్ట్ చేయండి...', 'अपना कोड यहाँ पेस्ट करें...'],
  'Review Results': ['సమీక్ష ఫలితాలు', 'समीक्षा परिणाम'],
  'Beginner explanations': ['ప్రారంభకుల వివరణలు', 'शुरुआती लोगों के लिए व्याख्या'],
  'Critical Risk': ['తీవ్రమైన ప్రమాదం', 'गंभीर जोखिम'],
  'High Risk': ['అధిక ప్రమాదం', 'उच्च जोखिम'],
  'Medium Risk': ['మధ్యస్థ ప్రమాదం', 'मध्यम जोखिम'],
  'Low Risk': ['తక్కువ ప్రమాదం', 'कम जोखिम'],
  'Full Review': ['పూర్తి సమీక్ష', 'पूर्ण समीक्षा'],
  'AI analysis: Completed': ['AI విశ్లేషణ: పూర్తయింది', 'AI विश्लेषण: पूरा हुआ'],
  'AI analysis: Unavailable': ['AI విశ్లేషణ: అందుబాటులో లేదు', 'AI विश्लेषण: उपलब्ध नहीं'],
  'Selected language:': ['ఎంచుకున్న భాష:', 'चयनित भाषा:'],
  'Detected language:': ['గుర్తించిన భాష:', 'पहचानी गई भाषा:'],
  'Code quality score': ['కోడ్ నాణ్యత స్కోర్', 'कोड गुणवत्ता स्कोर'],
  'Full-review score. Contributing sources: Static analysis findings, Grounded AI findings (high confidence only), Complexity metrics. Matching static findings take precedence to prevent double penalties. High confidence does not prove an AI finding is correct. This score is not a guarantee that code is bug-free.': ['పూర్తి సమీక్ష స్కోర్. స్టాటిక్ విశ్లేషణ ఫలితాలు, అధిక నమ్మకంతో ఉన్న AI ఫలితాలు మరియు సంక్లిష్టత కొలమానాలు ఇందులో భాగంగా ఉంటాయి. ఒకే సమస్యకు రెండుసార్లు స్కోర్ తగ్గకుండా స్టాటిక్ ఫలితాలకు ప్రాధాన్యత ఇస్తాం. అధిక నమ్మకం ఉన్నంత మాత్రాన AI ఫలితం సరైనదని నిర్ధారణ కాదు. ఈ స్కోర్ కోడ్‌లో బగ్‌లు లేవని హామీ ఇవ్వదు.', 'पूर्ण समीक्षा स्कोर। इसमें स्थिर विश्लेषण के निष्कर्ष, उच्च भरोसे वाले AI निष्कर्ष और जटिलता माप शामिल हैं। दोहरी कटौती रोकने के लिए समान स्थिर निष्कर्षों को प्राथमिकता दी जाती है। उच्च भरोसा AI निष्कर्ष के सही होने की गारंटी नहीं है। यह स्कोर बग-मुक्त कोड की गारंटी नहीं देता।'],
  'Correctness': ['సరైనత', 'शुद्धता'],
  'Security': ['భద్రత', 'सुरक्षा'],
  'Maintainability': ['నిర్వహణ సామర్థ్యం', 'रखरखाव क्षमता'],
  'Style': ['శైలి', 'शैली'],
  'How this score was calculated': ['ఈ స్కోర్ ఎలా లెక్కించబడింది', 'इस स्कोर की गणना कैसे की गई'],
  'AI Summary': ['AI సారాంశం', 'AI सारांश'],
  'Real Issues': ['నిజమైన సమస్యలు', 'वास्तविक समस्याएँ'],
  'Warnings': ['హెచ్చరికలు', 'चेतावनियाँ'],
  'Style Tips': ['శైలి సూచనలు', 'स्टाइल सुझाव'],
  'Issues to Fix': ['సరిచేయాల్సిన సమస్యలు', 'ठीक करने वाली समस्याएँ'],
  'No errors or warnings found': ['లోపాలు లేదా హెచ్చరికలు కనుగొనబడలేదు', 'कोई त्रुटि या चेतावनी नहीं मिली'],
  'Beginner-friendly explanation': ['ప్రారంభకులకు అనువైన వివరణ', 'शुरुआती लोगों के लिए आसान व्याख्या'],
  'Why this matters': ['ఇది ఎందుకు ముఖ్యం', 'यह क्यों महत्वपूर्ण है'],
  'Syntax error detail': ['సింటాక్స్ లోపం వివరాలు', 'सिंटैक्स त्रुटि का विवरण'],
  'Suggested fix': ['సూచించిన పరిష్కారం', 'सुझाया गया समाधान'],
  'Your decision:': ['మీ నిర్ణయం:', 'आपका निर्णय:'],
  'Your preferred approach': ['మీరు కోరుకునే విధానం', 'आपका पसंदीदा तरीका'],
  'Describe how your team would handle this instead…': ['మీ బృందం దీన్ని ఎలా పరిష్కరిస్తుందో వివరించండి…', 'बताएँ कि आपकी टीम इसके बजाय इसे कैसे संभालेगी…'],
  'Feedback': ['అభిప్రాయం', 'प्रतिक्रिया'],
  'recorded.': ['నమోదైంది.', 'दर्ज की गई।'],
  'Generating proposal…': ['ప్రతిపాదన రూపొందిస్తోంది…', 'प्रस्ताव तैयार हो रहा है…'],
  'Suggest a fix for this finding': ['ఈ సమస్యకు పరిష్కారాన్ని సూచించండి', 'इस निष्कर्ष के लिए समाधान सुझाएँ'],
  'Reject proposal': ['ప్రతిపాదనను తిరస్కరించండి', 'प्रस्ताव अस्वीकार करें'],
  'Review this proposal before applying it.': ['అమలు చేయడానికి ముందు ఈ ప్రతిపాదనను సమీక్షించండి.', 'लागू करने से पहले इस प्रस्ताव की समीक्षा करें।'],
  'Potential · verify context': ['సంభావ్య సమస్య · సందర్భాన్ని తనిఖీ చేయండి', 'संभावित · संदर्भ की जाँच करें'],
  'Team Standard:': ['టీమ్ ప్రమాణం:', 'टीम मानक:'],
  'Line': ['లైన్', 'लाइन'],
  'Some saved review information is unavailable:': ['సేవ్ చేసిన సమీక్షలోని కొంత సమాచారం అందుబాటులో లేదు:', 'सहेजी गई समीक्षा की कुछ जानकारी उपलब्ध नहीं है:'],
  'AI review unavailable.': ['AI సమీక్ష అందుబాటులో లేదు.', 'AI समीक्षा उपलब्ध नहीं है।'],
  'Retrying…': ['మళ్లీ ప్రయత్నిస్తోంది…', 'फिर से प्रयास हो रहा है…'],
  'Retry AI review': ['AI సమీక్షను మళ్లీ ప్రయత్నించండి', 'AI समीक्षा फिर से करें'],
  'Selected language': ['ఎంచుకున్న భాష', 'चयनित भाषा'],
  'Analyzing…': ['విశ్లేషిస్తోంది…', 'विश्लेषण हो रहा है…'],
  'Review Updated Code': ['నవీకరించిన కోడ్‌ను సమీక్షించండి', 'अपडेट किए गए कोड की समीक्षा करें'],
  'Paste your code and let the AI agent review it against your team\'s standards.': ['మీ కోడ్‌ను పేస్ట్ చేయండి. AI మీ బృంద ప్రమాణాల ప్రకారం సమీక్షిస్తుంది.', 'अपना कोड पेस्ट करें। AI एजेंट आपकी टीम के मानकों के अनुसार इसकी समीक्षा करेगा।'],
  'Completed': ['పూర్తయింది', 'पूर्ण'],
  'Partial': ['పాక్షికం', 'आंशिक'],
  'High': ['అధిక', 'उच्च'],
  'Medium': ['మధ్యస్థ', 'मध्यम'],
  'Low': ['తక్కువ', 'कम'],
  'Informational': ['సమాచారాత్మక', 'सूचनात्मक'],
  'Upload instructions': ['అప్‌లోడ్ సూచనలు', 'अपलोड निर्देश'],
  'Select a file or project to begin.': ['ప్రారంభించడానికి ఫైల్ లేదా ప్రాజెక్ట్‌ను ఎంచుకోండి.', 'शुरू करने के लिए फ़ाइल या प्रोजेक्ट चुनें।'],
  'Supported files': ['మద్దతు ఉన్న ఫైళ్లు', 'समर्थित फ़ाइलें'],
  'Maximum file size': ['గరిష్ఠ ఫైల్ పరిమాణం', 'अधिकतम फ़ाइल आकार'],
  'Back': ['వెనుకకు', 'वापस'],
  'Skip': ['దాటవేయి', 'छोड़ें'],
  'Finish': ['ముగించు', 'समाप्त करें'],
  'Replay onboarding': ['ప్రారంభ మార్గదర్శిని మళ్లీ చూడండి', 'ऑनबोर्डिंग फिर से देखें'],
  'Welcome to CodeGuard AI': ['CodeGuard AIకి స్వాగతం', 'CodeGuard AI में आपका स्वागत है'],
  'Your dashboard gives you a quick overview of code quality, recent reviews and project activity.': ['మీ డాష్‌బోర్డ్ కోడ్ నాణ్యత, ఇటీవలి సమీక్షలు మరియు ప్రాజెక్ట్ కార్యకలాపాల సంక్షిప్త వివరాలను చూపుతుంది.', 'आपका डैशबोर्ड कोड गुणवत्ता, हाल की समीक्षाओं और प्रोजेक्ट गतिविधि का सार दिखाता है।'],
  'Choose or upload a project and select the source files you want CodeGuard AI to inspect.': ['ప్రాజెక్ట్‌ను ఎంచుకోండి లేదా అప్‌లోడ్ చేసి, CodeGuard AI తనిఖీ చేయాల్సిన సోర్స్ ఫైళ్లను ఎంచుకోండి.', 'प्रोजेक्ट चुनें या अपलोड करें और वे स्रोत फ़ाइलें चुनें जिनकी CodeGuard AI जाँच करे।'],
  'Run a review to analyze correctness, security, maintainability and coding style.': ['సరైనత, భద్రత, నిర్వహణ సౌలభ్యం మరియు కోడింగ్ శైలిని విశ్లేషించడానికి సమీక్షను ప్రారంభించండి.', 'शुद्धता, सुरक्षा, रखरखाव और कोडिंग शैली का विश्लेषण करने के लिए समीक्षा चलाएँ।'],
  'Review findings by severity, read recommendations and inspect the relevant code lines before making changes.': ['తీవ్రత ఆధారంగా ఫలితాలను పరిశీలించండి, సూచనలు చదవండి మరియు మార్పులు చేసే ముందు సంబంధిత కోడ్ లైన్లను తనిఖీ చేయండి.', 'गंभीरता के अनुसार निष्कर्ष देखें, सुझाव पढ़ें और बदलाव करने से पहले संबंधित कोड पंक्तियाँ जाँचें।'],
  'Use review history to revisit results. Explore AutoFix, team standards and project history when available to your role.': ['ఫలితాలను మళ్లీ చూడటానికి సమీక్ష చరిత్రను ఉపయోగించండి. మీ పాత్రకు అందుబాటులో ఉన్నప్పుడు AutoFix, టీమ్ ప్రమాణాలు మరియు ప్రాజెక్ట్ చరిత్రను పరిశీలించండి.', 'परिणाम दोबारा देखने के लिए समीक्षा इतिहास उपयोग करें। अपनी भूमिका के अनुसार AutoFix, टीम मानक और प्रोजेक्ट इतिहास देखें।'],
  'Step': ['దశ', 'चरण'],
  'of': ['లో', 'में'],
  'Voice alerts': ['వాయిస్ హెచ్చరికలు', 'आवाज़ अलर्ट'],
  'Sound alerts': ['శబ్ద హెచ్చరికలు', 'ध्वनि अलर्ट'],
  'Enable voice announcements': ['వాయిస్ ప్రకటనలను ప్రారంభించండి', 'आवाज़ घोषणाएँ चालू करें'],
  'Enable alert sounds': ['హెచ్చరిక శబ్దాలను ప్రారంభించండి', 'अलर्ट ध्वनियाँ चालू करें'],
  'Open navigation': ['నావిగేషన్ తెరవండి', 'नेविगेशन खोलें'],
  'Close navigation': ['నావిగేషన్ మూసివేయండి', 'नेविगेशन बंद करें'],
  'Navigation': ['నావిగేషన్', 'नेविगेशन'],
  'View Recently Deleted': ['ఇటీవల తొలగించిన వాటిని చూడండి', 'हाल ही में हटाए गए देखें'],
  'Project quality score': ['ప్రాజెక్ట్ నాణ్యత స్కోరు', 'प्रोजेक्ट गुणवत्ता स्कोर'],
  'Target Language:': ['లక్ష్య భాష:', 'लक्ष्य भाषा:'],
  'Proposed': ['ప్రతిపాదిత', 'प्रस्तावित'],
  'No source changes were proposed.': ['సోర్స్ కోడ్ మార్పులు సూచించబడలేదు.', 'स्रोत कोड में कोई बदलाव प्रस्तावित नहीं किया गया।'],
  'Loading your saved review…': ['మీ సేవ్ చేసిన సమీక్ష లోడ్ అవుతోంది…', 'आपकी सहेजी गई समीक्षा लोड हो रही है…'],
  'Project name *': ['ప్రాజెక్ట్ పేరు *', 'प्रोजेक्ट का नाम *'],
  'Language *': ['భాష *', 'भाषा *'],
  'Code *': ['కోడ్ *', 'कोड *'],
  'AI analysis': ['AI విశ్లేషణ', 'AI विश्लेषण'],
  'Review ID': ['సమీక్ష ID', 'समीक्षा ID'],
  'Issues found': ['కనుగొన్న సమస్యలు', 'मिली समस्याएँ'],
  'ProjectUploadedFiles': ['ప్రాజెక్ట్ అప్‌లోడ్ చేసిన ఫైళ్లు', 'प्रोजेक्ट अपलोड की गई फ़ाइलें'],
  'Analysis statusIssues': ['విశ్లేషణ స్థితి / సమస్యలు', 'विश्लेषण स्थिति / समस्याएँ'],
  'Saved findings': ['సేవ్ చేసిన ఫలితాలు', 'सहेजे गए निष्कर्ष'],
  'Deleted': ['తొలగించబడింది', 'हटाया गया'],
  'Expires': ['గడువు ముగుస్తుంది', 'समाप्ति'],
  'Days remaining': ['మిగిలిన రోజులు', 'शेष दिन'],
  'Title *': ['శీర్షిక *', 'शीर्षक *'],
  'Description *': ['వివరణ *', 'विवरण *'],
  'Don’t have an account?': ['ఖాతా లేదా?', 'खाता नहीं है?'],
  "Don't have an account?": ['ఖాతా లేదా?', 'खाता नहीं है?'],
  'Create account': ['ఖాతాను సృష్టించండి', 'खाता बनाएँ'],
  'Already have an account?': ['ఇప్పటికే ఖాతా ఉందా?', 'पहले से खाता है?'],
  'Hide password': ['పాస్‌వర్డ్ దాచు', 'पासवर्ड छिपाएँ'],
  'Show password': ['పాస్‌వర్డ్ చూపు', 'पासवर्ड दिखाएँ'],
  'No per-file results were saved for this run.': ['ఈ రన్‌కు ఫైల్ వారీ ఫలితాలు సేవ్ కాలేదు.', 'इस रन के लिए फ़ाइल-वार परिणाम सहेजे नहीं गए।'],
  'No findings were saved for this file.': ['ఈ ఫైల్‌కు ఫలితాలు సేవ్ కాలేదు.', 'इस फ़ाइल के लिए कोई निष्कर्ष सहेजा नहीं गया।'],
  'ZIP entries not analyzed': ['విశ్లేషించని ZIP అంశాలు', 'विश्लेषण नहीं की गई ZIP प्रविष्टियाँ'],
  'Fixed code will appear here.': ['సరిచేసిన కోడ్ ఇక్కడ కనిపిస్తుంది.', 'ठीक किया गया कोड यहाँ दिखाई देगा।'],
  'Firebase not configured.': ['Firebase కాన్ఫిగర్ కాలేదు.', 'Firebase कॉन्फ़िगर नहीं है।'],
  'Add your credentials to': ['మీ ఆధారాలను ఇక్కడ జోడించండి', 'अपने क्रेडेंशियल यहाँ जोड़ें'],
  'to enable authentication.': ['ధృవీకరణను ప్రారంభించడానికి.', 'प्रमाणीकरण सक्षम करने के लिए।'],
  'You can still preview the UI — click Sign in to continue.': ['మీరు UI ప్రివ్యూ చూడవచ్చు — కొనసాగడానికి సైన్ ఇన్ క్లిక్ చేయండి.', 'आप UI का पूर्वावलोकन कर सकते हैं — जारी रखने के लिए साइन इन करें।'],
  'You can still preview the UI — click Create account to continue.': ['మీరు UI ప్రివ్యూ చూడవచ్చు — కొనసాగడానికి ఖాతా సృష్టించండి క్లిక్ చేయండి.', 'आप UI का पूर्वावलोकन कर सकते हैं — जारी रखने के लिए खाता बनाएँ।'],
  'Incorrect email or password.': ['ఇమెయిల్ లేదా పాస్‌వర్డ్ తప్పు.', 'ईमेल या पासवर्ड गलत है।'],
  'Please enter a valid email address.': ['సరైన ఇమెయిల్ చిరునామాను నమోదు చేయండి.', 'कृपया मान्य ईमेल पता दर्ज करें।'],
  'Too many attempts. Please wait and try again.': ['చాలా ప్రయత్నాలు జరిగాయి. కొద్దిసేపు వేచి మళ్లీ ప్రయత్నించండి.', 'बहुत अधिक प्रयास हुए। प्रतीक्षा करें और फिर कोशिश करें।'],
  'Network error. Check your connection and try again.': ['నెట్‌వర్క్ లోపం. కనెక్షన్ తనిఖీ చేసి మళ్లీ ప్రయత్నించండి.', 'नेटवर्क त्रुटि। कनेक्शन जाँचें और फिर कोशिश करें।'],
  'Passwords do not match.': ['పాస్‌వర్డ్‌లు సరిపోలలేదు.', 'पासवर्ड मेल नहीं खाते।'],
  'Password must be at least 6 characters.': ['పాస్‌వర్డ్ కనీసం 6 అక్షరాలు ఉండాలి.', 'पासवर्ड कम से कम 6 अक्षरों का होना चाहिए।'],
  'An account with this email already exists. Use the Sign in link below.': ['ఈ ఇమెయిల్‌తో ఖాతా ఇప్పటికే ఉంది. క్రింది సైన్ ఇన్ లింక్‌ను ఉపయోగించండి.', 'इस ईमेल से खाता पहले से मौजूद है। नीचे दिए साइन इन लिंक का उपयोग करें।'],
  'Registration failed. Please try again.': ['నమోదు విఫలమైంది. మళ్లీ ప్రయత్నించండి.', 'रजिस्ट्रेशन विफल हुआ। फिर कोशिश करें।'],
  'Sign-in failed. Please try again.': ['సైన్ ఇన్ విఫలమైంది. మళ్లీ ప్రయత్నించండి.', 'साइन इन विफल हुआ। फिर कोशिश करें।']
};

export function LanguageProvider({ children }) {
  const [language, setLanguage] = useState(() => {
    const saved = localStorage.getItem('codeguard-language');
    return ['en', 'te', 'hi'].includes(saved) ? saved : 'en';
  });

  const changeLanguage = (value) => {
    if (!['en', 'te', 'hi'].includes(value)) return;

    setLanguage(value);
    localStorage.setItem('codeguard-language', value);
  };

  const t = (key) =>
    translations[language]?.[key] ?? translations.en[key] ?? key;

  useEffect(() => {
    const translateTree = (root) => {
      if (!root) return;

      const walker = document.createTreeWalker(
        root,
        NodeFilter.SHOW_TEXT
      );

      let node;

      while ((node = walker.nextNode())) {
        const parent = node.parentElement;

        if (
          !parent ||
          parent.closest(
            'script, style, textarea, pre, code, [data-no-translate], [contenteditable="true"]'
          )
        ) {
          continue;
        }

        const entry = ORIGINAL_TEXT.get(node);

        const original =
          entry && node.nodeValue === entry.rendered
            ? entry.original
            : node.nodeValue;

        const translated =
          language === 'en'
            ? original
            : PAGE_TEXT[original.trim()]?.[
                language === 'te' ? 0 : 1
              ] ?? original;

        ORIGINAL_TEXT.set(node, {
          original,
          rendered: translated
        });

        if (node.nodeValue !== translated) {
          node.nodeValue = translated;
        }
      }

      root
        .querySelectorAll?.(
          'input[placeholder], textarea[placeholder], button[title], [aria-label]'
        )
        .forEach((el) => {
          let savedAttributes = ORIGINAL_ATTRIBUTES.get(el);

          if (!savedAttributes) {
            savedAttributes = {};
            ORIGINAL_ATTRIBUTES.set(el, savedAttributes);
          }

          ['placeholder', 'title', 'aria-label'].forEach((attr) => {
            const currentValue = el.getAttribute(attr);

            if (currentValue === null) return;

            const originalKey = `original_${attr}`;
            const renderedKey = `rendered_${attr}`;

            const original =
              savedAttributes[renderedKey] === currentValue
                ? savedAttributes[originalKey]
                : currentValue;

            const translated =
              language === 'en'
                ? original
                : PAGE_TEXT[original]?.[
                    language === 'te' ? 0 : 1
                  ] ?? original;

            savedAttributes[originalKey] = original;
            savedAttributes[renderedKey] = translated;

            if (currentValue !== translated) {
              el.setAttribute(attr, translated);
            }
          });
        });
    };

    translateTree(document.body);

    const observer = new MutationObserver((records) => {
      records.forEach((record) => {
        if (record.type === 'childList') {
          record.addedNodes.forEach((node) => {
            if (node.nodeType === Node.ELEMENT_NODE) {
              translateTree(node);
            } else if (
              node.nodeType === Node.TEXT_NODE &&
              node.parentElement
            ) {
              translateTree(node.parentElement);
            }
          });
        } else if (
          record.type === 'characterData' &&
          record.target.parentElement
        ) {
          translateTree(record.target.parentElement);
        }
      });
    });

    observer.observe(document.body, {
      childList: true,
      subtree: true,
      characterData: true
    });

    return () => observer.disconnect();
  }, [language]);

  return (
    <LanguageContext.Provider
      value={{ language, changeLanguage, t }}
    >
      {children}
    </LanguageContext.Provider>
  );
}

export function useLanguage() {
  return useContext(LanguageContext);
}