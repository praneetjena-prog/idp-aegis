export type Json = string | number | boolean | null | { [key: string]: Json | undefined } | Json[];

export type Database = {
  // Allows to automatically instantiate createClient with right options
  // instead of createClient<Database, { PostgrestVersion: 'XX' }>(URL, KEY)
  __InternalSupabase: {
    PostgrestVersion: "14.5";
  };
  public: {
    Tables: {
      alert_acknowledgements: {
        Row: {
          acknowledged_at: string;
          acknowledged_by: string | null;
          alert_key: string;
          facility_id: string;
        };
        Insert: {
          acknowledged_at?: string;
          acknowledged_by?: string | null;
          alert_key: string;
          facility_id?: string;
        };
        Update: {
          acknowledged_at?: string;
          acknowledged_by?: string | null;
          alert_key?: string;
          facility_id?: string;
        };
        Relationships: [];
      };
      devices: {
        Row: {
          created_at: string;
          id: string;
          ingest_key: string;
          label: string;
          last_seen_at: string | null;
        };
        Insert: {
          created_at?: string;
          id: string;
          ingest_key: string;
          label: string;
          last_seen_at?: string | null;
        };
        Update: {
          created_at?: string;
          id?: string;
          ingest_key?: string;
          label?: string;
          last_seen_at?: string | null;
        };
        Relationships: [];
      };
      facility_settings: {
        Row: {
          id: string;
          params: Json;
          updated_at: string;
        };
        Insert: {
          id?: string;
          params?: Json;
          updated_at?: string;
        };
        Update: {
          id?: string;
          params?: Json;
          updated_at?: string;
        };
        Relationships: [];
      };
      maintenance_events: {
        Row: {
          asset_code: string;
          asset_id: string;
          created_at: string;
          date: string;
          end_time: string;
          facility_id: string;
          id: string;
          location: string | null;
          parts: string | null;
          priority: string;
          sop: string | null;
          start_time: string;
          status: string;
          subsystem: string | null;
          task_type: string;
          technician: string | null;
          title: string;
          updated_at: string;
          window_reason: string | null;
        };
        Insert: {
          asset_code: string;
          asset_id: string;
          created_at?: string;
          date: string;
          end_time: string;
          facility_id?: string;
          id: string;
          location?: string | null;
          parts?: string | null;
          priority?: string;
          sop?: string | null;
          start_time: string;
          status?: string;
          subsystem?: string | null;
          task_type?: string;
          technician?: string | null;
          title: string;
          updated_at?: string;
          window_reason?: string | null;
        };
        Update: {
          asset_code?: string;
          asset_id?: string;
          created_at?: string;
          date?: string;
          end_time?: string;
          facility_id?: string;
          id?: string;
          location?: string | null;
          parts?: string | null;
          priority?: string;
          sop?: string | null;
          start_time?: string;
          status?: string;
          subsystem?: string | null;
          task_type?: string;
          technician?: string | null;
          title?: string;
          updated_at?: string;
          window_reason?: string | null;
        };
        Relationships: [];
      };
      profiles: {
        Row: {
          avatar_url: string | null;
          created_at: string;
          email: string;
          facility_id: string | null;
          full_name: string | null;
          id: string;
          last_sign_in_at: string | null;
          role: string;
          updated_at: string;
        };
        Insert: {
          avatar_url?: string | null;
          created_at?: string;
          email: string;
          facility_id?: string | null;
          full_name?: string | null;
          id: string;
          last_sign_in_at?: string | null;
          role?: string;
          updated_at?: string;
        };
        Update: {
          avatar_url?: string | null;
          created_at?: string;
          email?: string;
          facility_id?: string | null;
          full_name?: string | null;
          id?: string;
          last_sign_in_at?: string | null;
          role?: string;
          updated_at?: string;
        };
        Relationships: [];
      };
      sensor_readings: {
        Row: {
          asset: string;
          device_id: string;
          id: number;
          metric: string;
          recorded_at: string;
          unit: string | null;
          value: number;
        };
        Insert: {
          asset?: string;
          device_id: string;
          id?: number;
          metric: string;
          recorded_at?: string;
          unit?: string | null;
          value: number;
        };
        Update: {
          asset?: string;
          device_id?: string;
          id?: number;
          metric?: string;
          recorded_at?: string;
          unit?: string | null;
          value?: number;
        };
        Relationships: [
          {
            foreignKeyName: "sensor_readings_device_id_fkey";
            columns: ["device_id"];
            isOneToOne: false;
            referencedRelation: "devices";
            referencedColumns: ["id"];
          },
        ];
      };
      work_orders: {
        Row: {
          asset: string;
          assigned_to: string | null;
          created_at: string;
          created_by: string | null;
          diagnosis: string | null;
          facility_id: string;
          id: string;
          priority: string;
          status: string;
          updated_at: string;
        };
        Insert: {
          asset: string;
          assigned_to?: string | null;
          created_at?: string;
          created_by?: string | null;
          diagnosis?: string | null;
          facility_id?: string;
          id: string;
          priority?: string;
          status?: string;
          updated_at?: string;
        };
        Update: {
          asset?: string;
          assigned_to?: string | null;
          created_at?: string;
          created_by?: string | null;
          diagnosis?: string | null;
          facility_id?: string;
          id?: string;
          priority?: string;
          status?: string;
          updated_at?: string;
        };
        Relationships: [];
      };
    };
    Views: {
      [_ in never]: never;
    };
    Functions: {
      [_ in never]: never;
    };
    Enums: {
      [_ in never]: never;
    };
    CompositeTypes: {
      [_ in never]: never;
    };
  };
};

type DatabaseWithoutInternals = Omit<Database, "__InternalSupabase">;

type DefaultSchema = DatabaseWithoutInternals[Extract<keyof Database, "public">];

export type Tables<
  DefaultSchemaTableNameOrOptions extends
    | keyof (DefaultSchema["Tables"] & DefaultSchema["Views"])
    | { schema: keyof DatabaseWithoutInternals },
  TableName extends (DefaultSchemaTableNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals;
  }
    ? keyof (DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"] &
        DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Views"])
    : never) = never,
> = DefaultSchemaTableNameOrOptions extends {
  schema: keyof DatabaseWithoutInternals;
}
  ? (DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"] &
      DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Views"])[TableName] extends {
      Row: infer R;
    }
    ? R
    : never
  : DefaultSchemaTableNameOrOptions extends keyof (DefaultSchema["Tables"] & DefaultSchema["Views"])
    ? (DefaultSchema["Tables"] & DefaultSchema["Views"])[DefaultSchemaTableNameOrOptions] extends {
        Row: infer R;
      }
      ? R
      : never
    : never;

export type TablesInsert<
  DefaultSchemaTableNameOrOptions extends
    | keyof DefaultSchema["Tables"]
    | { schema: keyof DatabaseWithoutInternals },
  TableName extends (DefaultSchemaTableNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals;
  }
    ? keyof DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"]
    : never) = never,
> = DefaultSchemaTableNameOrOptions extends {
  schema: keyof DatabaseWithoutInternals;
}
  ? DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"][TableName] extends {
      Insert: infer I;
    }
    ? I
    : never
  : DefaultSchemaTableNameOrOptions extends keyof DefaultSchema["Tables"]
    ? DefaultSchema["Tables"][DefaultSchemaTableNameOrOptions] extends {
        Insert: infer I;
      }
      ? I
      : never
    : never;

export type TablesUpdate<
  DefaultSchemaTableNameOrOptions extends
    | keyof DefaultSchema["Tables"]
    | { schema: keyof DatabaseWithoutInternals },
  TableName extends (DefaultSchemaTableNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals;
  }
    ? keyof DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"]
    : never) = never,
> = DefaultSchemaTableNameOrOptions extends {
  schema: keyof DatabaseWithoutInternals;
}
  ? DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"][TableName] extends {
      Update: infer U;
    }
    ? U
    : never
  : DefaultSchemaTableNameOrOptions extends keyof DefaultSchema["Tables"]
    ? DefaultSchema["Tables"][DefaultSchemaTableNameOrOptions] extends {
        Update: infer U;
      }
      ? U
      : never
    : never;

export type Enums<
  DefaultSchemaEnumNameOrOptions extends
    | keyof DefaultSchema["Enums"]
    | { schema: keyof DatabaseWithoutInternals },
  EnumName extends (DefaultSchemaEnumNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals;
  }
    ? keyof DatabaseWithoutInternals[DefaultSchemaEnumNameOrOptions["schema"]]["Enums"]
    : never) = never,
> = DefaultSchemaEnumNameOrOptions extends {
  schema: keyof DatabaseWithoutInternals;
}
  ? DatabaseWithoutInternals[DefaultSchemaEnumNameOrOptions["schema"]]["Enums"][EnumName]
  : DefaultSchemaEnumNameOrOptions extends keyof DefaultSchema["Enums"]
    ? DefaultSchema["Enums"][DefaultSchemaEnumNameOrOptions]
    : never;

export type CompositeTypes<
  PublicCompositeTypeNameOrOptions extends
    | keyof DefaultSchema["CompositeTypes"]
    | { schema: keyof DatabaseWithoutInternals },
  CompositeTypeName extends (PublicCompositeTypeNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals;
  }
    ? keyof DatabaseWithoutInternals[PublicCompositeTypeNameOrOptions["schema"]]["CompositeTypes"]
    : never) = never,
> = PublicCompositeTypeNameOrOptions extends {
  schema: keyof DatabaseWithoutInternals;
}
  ? DatabaseWithoutInternals[PublicCompositeTypeNameOrOptions["schema"]]["CompositeTypes"][CompositeTypeName]
  : PublicCompositeTypeNameOrOptions extends keyof DefaultSchema["CompositeTypes"]
    ? DefaultSchema["CompositeTypes"][PublicCompositeTypeNameOrOptions]
    : never;

export const Constants = {
  public: {
    Enums: {},
  },
} as const;
