import LegalPage from './LegalPage'
import { Helmet } from 'react-helmet-async'

const sections = [
  {
    title: 'Information We Collect',
    paragraphs: [
      'When you create an account or sign in using Google, we may collect your name, email address, profile image, unique account identifiers, and authentication information necessary to provide our services.',
      'If you connect your YouTube account, we may access information that you explicitly authorize through Google OAuth, including channel information, uploaded video metadata, and permissions required for features such as video uploads and channel management.',
      'We also collect technical information such as browser type, operating system, device identifiers, IP address, referral URLs, usage statistics, and diagnostic logs to maintain platform security and performance.',
      'Any content, prompts, documents, media files, or other information that you upload or generate within the platform may be stored and processed to provide the requested functionality.',
    ],
  },
  {
    title: 'How We Use Information',
    paragraphs: [
      'We use collected information to create and manage user accounts, authenticate access, provide platform functionality, process subscriptions, and deliver customer support.',
      'Information may be used to generate content, process uploads, manage connected services, and enable integrations requested by users.',
      'We use technical and usage data to monitor service health, troubleshoot issues, prevent fraud, detect abuse, improve product performance, and develop new features.',
      'We may communicate with users regarding account activity, service updates, security notifications, billing matters, and important changes to the platform.',
    ],
  },
  {
    title: 'Google and YouTube Data',
    paragraphs: [
      'When users connect a Google or YouTube account, access to Google user data is limited to the permissions explicitly granted during the authorization process.',
      'YouTube-related data is used solely to provide requested functionality such as viewing channel information, managing uploads, publishing videos, or accessing content associated with the connected account.',
      'We do not use Google Workspace APIs or YouTube data to develop, improve, or train generalized artificial intelligence or machine learning models.',
      'Users may revoke access to their Google account at any time through their Google Security Settings or by disconnecting the integration within the platform.',
    ],
  },
  {
    title: 'Cookies and Analytics',
    paragraphs: [
      'We use cookies, local storage, and similar technologies to maintain user sessions, remember preferences, improve user experience, and provide essential platform functionality.',
      'Analytics tools may be used to understand how users interact with the platform, identify performance issues, and improve service quality. These tools collect aggregated and anonymized information whenever possible.',
    ],
  },
  {
    title: 'Data Sharing and Disclosure',
    paragraphs: [
      'We do not sell, rent, or trade personal information to third parties.',
      'Information may be shared with trusted service providers that assist with hosting, authentication, payment processing, analytics, customer support, cloud infrastructure, and operational services necessary to run the platform.',
      'We may disclose information when required by law, legal process, governmental request, or when necessary to protect the rights, safety, security, or integrity of the platform and its users.',
    ],
  },
  {
    title: 'Data Retention',
    paragraphs: [
      'We retain information only for as long as necessary to provide services, maintain business operations, comply with legal obligations, resolve disputes, and enforce our agreements.',
      'Account information may remain in backups or archival systems for a limited period after deletion where required for security, legal, or operational purposes.',
    ],
  },
  {
    title: 'Data Security',
    paragraphs: [
      'We implement reasonable administrative, technical, and organizational safeguards designed to protect information against unauthorized access, disclosure, alteration, or destruction.',
      'While we strive to protect user information, no internet transmission or storage system can be guaranteed to be completely secure.',
    ],
  },
  {
    title: 'Your Rights and Choices',
    paragraphs: [
      'Users may request access to, correction of, or deletion of their personal information, subject to applicable legal requirements.',
      'Users may disconnect third-party integrations, revoke OAuth permissions, or close their accounts at any time where supported by the platform.',
      'Depending on your jurisdiction, you may have additional privacy rights under applicable data protection laws.',
    ],
  },
  {
    title: 'Third-Party Services',
    paragraphs: [
      'The platform may integrate with third-party services including Google, YouTube, payment processors, cloud providers, and other external services. Use of those services may also be governed by their respective privacy policies and terms.',
    ],
  },
  {
    title: 'Changes to This Policy',
    paragraphs: [
      'We may update this Privacy Policy from time to time to reflect changes in our services, legal requirements, or operational practices. Updated versions will be posted on this page together with the revised effective date.',
    ],
  },
  {
    title: 'Contact Us',
    paragraphs: [
      'If you have questions, concerns, or requests regarding this Privacy Policy or our data practices, please contact us using the support channels provided within the platform or through the contact information listed on our website.',
      'Hubive is operated by Fortiv, based in TamilNadu, India.',
      'Contact: gokkul04@gmail.com',
    ],
  },
]

export default function PrivacyPage() {
  return (
    <>
      <Helmet>
        <title>Privacy Policy | Hubive</title>
        <meta name="description" content="Privacy Policy for Hubive. Learn what information we collect and how we use it." />
      </Helmet>
      <LegalPage
        title="Privacy Policy"
        updatedAt="June, 2026"
        intro="This policy explains what information we collect, how we use it, and the choices you have when using Hubive."
        sections={sections}
      />
    </>
  )
}