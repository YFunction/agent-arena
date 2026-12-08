import React from 'react';
import './ui.css';

export const Card: React.FC<{
  children: React.ReactNode;
  interactive?: boolean;
  onClick?: () => void;
  className?: string;
}> = ({ children, interactive = false, onClick, className = '' }) => (
  <section
    className={`apple-card ${interactive ? 'apple-card--interactive' : ''} ${className}`}
    onClick={onClick}
  >
    {children}
  </section>
);

export const Button: React.FC<
  React.ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: 'primary' | 'secondary';
  }
> = ({ variant = 'primary', className = '', children, ...rest }) => (
  <button
    type="button"
    className={`apple-btn apple-btn--${variant} ${className}`}
    {...rest}
  >
    {children}
  </button>
);

export const Tag: React.FC<{
  tone?: 'pass' | 'fail' | 'blocked' | 'warn' | 'unscored' | 'neutral';
  children: React.ReactNode;
}> = ({ tone = 'neutral', children }) => (
  <span className={`apple-tag apple-tag--${tone}`}>{children}</span>
);
