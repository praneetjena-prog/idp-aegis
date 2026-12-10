import React from 'react';
import { Menu, MapPin } from 'lucide-react';
import { UserRoleDropdown } from './UserRoleDropdown';

/**
 * Compact, responsive top application bar for AEGIS.
 * - Mobile drawer navigation toggle (Menu icon, hidden on md+ where SideRail is persistent)
 * - Brand identity & facility location
 * - User role dropdown
 */
export const TopHeader = React.memo(({ onToggleNavigation }) => {
  return (
    <header className="sticky top-0 z-40 bg-[#FFFFFF] dark:bg-[#141B22] border-b border-[#D2C9BA] dark:border-[#2C3847] shadow-xs select-none">
      <div className="h-14 px-3 sm:px-4 lg:px-6 flex items-center justify-between gap-2 sm:gap-4">
        {/* Left: Mobile Drawer Toggle + AEGIS Brand + Facility Context */}
        <div className="flex items-center gap-2 sm:gap-3 shrink-0">
          {/* Mobile-only navigation drawer toggle (hidden on md+ where SideRail handles navigation) */}
          <button
            type="button"
            onClick={onToggleNavigation}
            title="Toggle navigation"
            aria-label="Toggle navigation"
            className="flex md:hidden w-8 h-8 items-center justify-center rounded-lg border border-[#D2C9BA] dark:border-[#2C3847] bg-[#FAF8F4] dark:bg-[#1A222B] hover:border-[#2C6E9B] text-[#554D42] dark:text-[#C5BCAD] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[#2C6E9B] transition-colors cursor-pointer"
          >
            <Menu size={17} />
          </button>

          {/* AEGIS Brand Identity */}
          <div className="flex items-center gap-2 shrink-0">
            <div className="flex items-center gap-1.5 leading-none">
              <span className="font-display text-[15px] sm:text-[16px] font-bold tracking-tight text-[#1F2933] dark:text-[#FAF8F4] uppercase">
                AEGIS
              </span>
              <span className="font-mono text-[9px] px-1.5 py-0.5 rounded bg-[#2C6E9B]/10 text-[#2C6E9B] dark:text-[#63B3ED] font-bold uppercase border border-[#2C6E9B]/35 dark:border-[#63B3ED]/30">
                Intel
              </span>
            </div>
          </div>

          {/* Facility Location Tag */}
          <div className="hidden sm:flex items-center gap-1.5 pl-2 border-l border-[#E6E0D6] dark:border-[#2C3847] text-[11px] font-mono text-[#554D42] dark:text-[#C5BCAD] shrink-0">
            <MapPin size={12} className="text-[#8A8175] shrink-0" />
            <span className="font-semibold hidden lg:inline">Central Campus</span>
            <span className="px-1.5 py-0.2 rounded bg-[#FAF8F4] dark:bg-[#1A222B] border border-[#C8BEAE] dark:border-[#334155] text-[#6E6558] dark:text-[#A0988A] text-[10px]">
              Unit 01
            </span>
          </div>
        </div>

        {/* Right: Account & Role Menu */}
        <div className="flex items-center gap-2 shrink-0">
          <UserRoleDropdown />
        </div>
      </div>
    </header>
  );
});
