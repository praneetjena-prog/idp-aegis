import React from 'react';

export const Card = ({ children, className = '', hover = false, padding = true, ...props }) => {
  return (
    <div
      className={`bg-[#FFFFFF] dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] rounded-xl shadow-xs ${padding ? 'p-4' : ''} ${hover ? 'hover:border-[#2C6E9B] dark:hover:border-[#63B3ED] hover:bg-[#FAF8F4] dark:hover:bg-[#1F2933] transition-colors cursor-pointer' : ''} ${className}`}
      {...props}
    >
      {children}
    </div>
  );
};

export const CardHeader = ({ children, className = '' }) => (
  <div className={`flex items-center justify-between gap-3 mb-3 pb-2.5 border-b border-[#E6E0D6] dark:border-[#2C3847] ${className}`}>{children}</div>
);

export const CardTitle = ({ children, className = '' }) => (
  <h3 className={`font-display text-[13px] font-semibold text-[#1F2933] dark:text-[#FAF8F4] ${className}`}>{children}</h3>
);
