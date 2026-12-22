import LegalPage from './LegalPage'
import { Helmet } from 'react-helmet-async'

const sections = [
  {
    title: 'Acceptance of Terms',
    paragraphs: [
      'By accessing, registering for, or using Hubive, you agree to be bound by these Terms of Service and all applicable laws and regulations. If you do not agree with these terms, you must not use the platform.',
      'These Terms constitute a legally binding agreement between you and Hubive regarding your use of the service.',
    ],
  },

  {
    title: 'Eligibility',
    paragraphs: [
      'You must be at least 18 years old or the age of legal majority in your jurisdiction to use the platform. By using the service, you represent and warrant that you meet these eligibility requirements.',
      'If you are using the service on behalf of a company, organization, or other legal entity, you represent that you have authority to bind that entity to these Terms.',
    ],
  },

  {
    title: 'Account Registration and Security',
    paragraphs: [
      'Certain features require the creation of an account. You agree to provide accurate, current, and complete information during registration and to keep your account information updated.',
      'You are responsible for maintaining the confidentiality of your login credentials and for all activities that occur under your account.',
      'You must immediately notify us if you suspect unauthorized access to your account or any security breach.',
    ],
  },

  {
    title: 'Google and Third-Party Integrations',
    paragraphs: [
      'The platform may allow users to connect third-party services including Google, YouTube, cloud storage providers, and other external platforms.',
      'By connecting a third-party account, you authorize Hubive to access and process the information necessary to provide the requested functionality.',
      'Your use of third-party services may also be governed by the terms and privacy policies of those providers.',
    ],
  },

  {
    title: 'Subscriptions, Billing, and Payments',
    paragraphs: [
      'Certain features of the platform require a paid subscription or one-time purchase. Pricing, billing cycles, and feature availability are displayed before purchase.',
      'Subscriptions automatically renew unless canceled before the next billing cycle.',
      'Payments are processed through authorized third-party payment providers. Hubive does not store complete payment card information.',
      'Failure to maintain valid payment information may result in suspension or termination of access to paid features.',
    ],
  },

  {
    title: 'Refund Policy',
    paragraphs: [
      'Unless otherwise required by applicable law, subscription fees and service charges are non-refundable.',
      'Refund requests may be reviewed on a case-by-case basis at our sole discretion.',
    ],
  },

  {
    title: 'Acceptable Use',
    paragraphs: [
      'You agree not to use the platform for unlawful, fraudulent, abusive, harmful, or deceptive purposes.',
      'You may not upload, distribute, or generate content that violates intellectual property rights, privacy rights, applicable laws, or third-party rights.',
      'You may not attempt to gain unauthorized access to systems, interfere with platform operations, bypass security mechanisms, scrape data, reverse engineer the service, or misuse APIs.',
      'You may not use the platform to distribute malware, spam, phishing content, or other harmful material.',
    ],
  },

  {
    title: 'User Content',
    paragraphs: [
      'You retain ownership of content that you upload, submit, or create through the platform.',
      'By using the service, you grant Hubive a limited license to host, process, store, transmit, and display such content solely for the purpose of providing and improving the service.',
      'You are solely responsible for the legality, accuracy, and appropriateness of the content you upload or generate.',
    ],
  },

  {
    title: 'Generated Content',
    paragraphs: [
      'The platform may provide automated features that generate content, recommendations, summaries, media, or other outputs.',
      'Generated outputs may contain inaccuracies, omissions, or unexpected results and should be independently reviewed before reliance or publication.',
      'You remain solely responsible for evaluating and using any generated content.',
    ],
  },

  {
    title: 'Intellectual Property',
    paragraphs: [
      'The Hubive platform, including its software, designs, branding, interfaces, features, documentation, and underlying technology, is protected by intellectual property laws.',
      'Except as expressly permitted, no part of the platform may be copied, modified, distributed, sold, sublicensed, or exploited without prior written permission.',
    ],
  },

  {
    title: 'Service Availability',
    paragraphs: [
      'We strive to maintain reliable service availability but do not guarantee uninterrupted access, error-free operation, or continuous availability.',
      'Maintenance, updates, outages, infrastructure failures, or circumstances beyond our control may temporarily affect service availability.',
    ],
  },

  {
    title: 'Suspension and Termination',
    paragraphs: [
      'We reserve the right to suspend, restrict, or terminate access to the platform if we reasonably believe a user has violated these Terms, abused the service, created security risks, or engaged in unlawful conduct.',
      'We may also discontinue features or services at our discretion with reasonable notice where practical.',
    ],
  },

  {
    title: 'Disclaimers',
    paragraphs: [
      'The platform is provided on an "as is" and "as available" basis without warranties of any kind, whether express, implied, statutory, or otherwise.',
      'To the fullest extent permitted by law, Hubive disclaims all warranties including merchantability, fitness for a particular purpose, non-infringement, availability, and accuracy.',
    ],
  },

  {
    title: 'Limitation of Liability',
    paragraphs: [
      'To the maximum extent permitted by law, Hubive and its affiliates, officers, employees, contractors, and partners shall not be liable for any indirect, incidental, consequential, special, punitive, or exemplary damages arising from the use of the platform.',
      'Our total liability for any claim relating to the service shall not exceed the amount paid by the user to Hubive during the twelve months preceding the claim.',
    ],
  },

  {
    title: 'Indemnification',
    paragraphs: [
      'You agree to defend, indemnify, and hold harmless Hubive and its affiliates from any claims, damages, liabilities, losses, costs, and expenses arising from your use of the service, violation of these Terms, or infringement of any third-party rights.',
    ],
  },

  {
    title: 'Privacy',
    paragraphs: [
      'Your use of the platform is also governed by our Privacy Policy, which explains how we collect, use, store, and protect information.',
    ],
  },

  {
    title: 'Changes to the Terms',
    paragraphs: [
      'We may modify these Terms from time to time. Updated versions will be posted on this page with a revised effective date.',
      'Continued use of the service after changes become effective constitutes acceptance of the updated Terms.',
    ],
  },

  {
    title: 'Governing Law',
    paragraphs: [
      'These Terms shall be governed by and construed in accordance with the laws applicable in the jurisdiction in which Hubive operates, without regard to conflict of law principles.',
    ],
  },

  {
    title: 'Contact Information',
    paragraphs: [
      'For questions regarding these Terms, legal notices, or compliance matters, please contact us through the support channels provided on the platform or via the contact information published on our website.',
      'Hubive is operated by Fortiv, based in TamilNadu, India.',
      'Contact: gokkul04@gmail.com',
    ],
  },
]

export default function TermsOfService() {
  return (
    <>
      <Helmet>
        <title>Terms of Service | Hubive</title>
        <meta name="description" content="Terms of Service for Hubive. Rules for using the platform, subscriptions, and account responsibilities." />
      </Helmet>
      <LegalPage
        title="Terms of Service"
        updatedAt="June, 2026"
        intro="These terms govern access to Hubive and explain the rules for using the platform, subscriptions, and account responsibilities."
        sections={sections}
      />
    </>
  )
}