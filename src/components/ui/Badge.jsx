import React from 'react';

export const Badge = ({ variant = 'nominal', children, className = '' }) => {
  const variants = {
    nominal: "bg-[#2E7D5B]/10 text-[#2E7D5B] dark:text-[#4ADE80] border-[#2E7D5B]/45 dark:border-[#4ADE80]/35",
    attention: "bg-[#B07B1C]/10 text-[#B07B1C] dark:text-[#FBBF24] border-[#B07B1C]/45 dark:border-[#FBBF24]/35",
    critical: "bg-[#C05043]/10 text-[#C05043] dark:text-[#F87171] border-[#C05043]/45 dark:border-[#F87171]/35",
    info: "bg-[#2C6E9B]/10 text-[#2C6E9B] dark:text-[#63B3ED] border-[#2C6E9B]/45 dark:border-[#63B3ED]/35",
    neutral: "bg-[#E6E0D6] dark:bg-[#232D38] text-[#6E6558] dark:text-[#C5BCAD] border-[#C8BEAE] dark:border-[#334155]"
  };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded-md text-[10px] font-mono font-semibold tracking-wider uppercase border ${variants[variant]} ${className}`}>
      {children}
    </span>
  );
};
