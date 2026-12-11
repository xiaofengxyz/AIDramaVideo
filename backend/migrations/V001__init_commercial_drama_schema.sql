-- ============================================================================
-- 迁移版本: V001__init_commercial_drama_schema.sql
-- 说明: 建立全局跨剧演员资产库、剧目选角换装覆写表、分镜及单卡串行任务队列
-- ============================================================================

CREATE TABLE IF NOT EXISTS actor_assets (
    id                      VARCHAR(36) PRIMARY KEY,
    stage_name              VARCHAR(100) NOT NULL UNIQUE,
    gender                  VARCHAR(20)  NOT NULL DEFAULT 'unknown',
    age_range               VARCHAR(32)  DEFAULT '',
    base_prompt             TEXT         NOT NULL DEFAULT '',
    negative_prompt         TEXT         NOT NULL DEFAULT '',
    portrait_path           VARCHAR(512) DEFAULT '',
    turnaround_front_path   VARCHAR(512) DEFAULT '',
    turnaround_side_path    VARCHAR(512) DEFAULT '',
    turnaround_back_path    VARCHAR(512) DEFAULT '',
    expression_sheet_path   VARCHAR(512) DEFAULT '',
    lora_path               VARCHAR(512) DEFAULT '',
    lora_trigger_word       VARCHAR(255) DEFAULT '',
    lora_weight             REAL         NOT NULL DEFAULT 0.8,
    tts_provider            VARCHAR(50)  NOT NULL DEFAULT 'cosyvoice2',
    tts_voice_id            VARCHAR(128) DEFAULT '',
    model_3d_path           VARCHAR(512) DEFAULT '',
    model_3d_format         VARCHAR(16)  DEFAULT 'vrm',
    license_type            VARCHAR(64)  NOT NULL DEFAULT 'COMMERCIAL_OWNED',
    commercial_license_note TEXT         DEFAULT '',
    created_at              TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at              TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS projects (
    id                      VARCHAR(36)  PRIMARY KEY,
    title                   VARCHAR(200) NOT NULL,
    genre                   VARCHAR(64)  DEFAULT '都市逆袭',
    aspect_ratio            VARCHAR(16)  NOT NULL DEFAULT '9:16',
    target_width            INTEGER      NOT NULL DEFAULT 1080,
    target_height           INTEGER      NOT NULL DEFAULT 1920,
    target_fps              INTEGER      NOT NULL DEFAULT 30,
    enable_ai_watermark     BOOLEAN      NOT NULL DEFAULT 1,
    watermark_text          VARCHAR(128) NOT NULL DEFAULT '内容由 AI 辅助生成',
    created_at              TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at              TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS project_actor_casts (
    id                      VARCHAR(36)  PRIMARY KEY,
    project_id              VARCHAR(36)  NOT NULL,
    actor_id                VARCHAR(36)  NOT NULL,
    role_name               VARCHAR(100) NOT NULL,
    role_description        TEXT         DEFAULT '',
    outfit_override_prompt  TEXT         DEFAULT '',
    outfit_ref_image_path   VARCHAR(512) DEFAULT '',
    hair_ref_image_path     VARCHAR(512) DEFAULT '',
    material_override_json  TEXT         DEFAULT '{}',
    is_lead                 BOOLEAN      NOT NULL DEFAULT 0,
    created_at              TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (actor_id)   REFERENCES actor_assets(id) ON DELETE RESTRICT,
    UNIQUE (project_id, role_name)
);

CREATE TABLE IF NOT EXISTS episodes (
    id                      VARCHAR(36)  PRIMARY KEY,
    project_id              VARCHAR(36)  NOT NULL,
    episode_number          INTEGER      NOT NULL,
    title                   VARCHAR(200) NOT NULL,
    bgm_path                VARCHAR(512) DEFAULT '',
    final_video_path        VARCHAR(512) DEFAULT '',
    status                  VARCHAR(32)  NOT NULL DEFAULT 'DRAFT',
    created_at              TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    UNIQUE (project_id, episode_number)
);

CREATE TABLE IF NOT EXISTS shots (
    id                      VARCHAR(36)  PRIMARY KEY,
    episode_id              VARCHAR(36)  NOT NULL,
    sequence_order          INTEGER      NOT NULL,
    cast_id                 VARCHAR(36)  DEFAULT NULL,
    render_engine           VARCHAR(32)  NOT NULL DEFAULT 'BLENDER_EEVEE',
    is_golden_3s            BOOLEAN      NOT NULL DEFAULT 0,
    dialogue_text           TEXT         DEFAULT '',
    action_prompt           TEXT         DEFAULT '',
    bvh_motion_path         VARCHAR(512) DEFAULT '',
    camera_preset           VARCHAR(64)  DEFAULT 'MEDIUM_PUSH_IN',
    max_duration_sec        REAL         NOT NULL DEFAULT 2.8,
    keyframe_image_path     VARCHAR(512) DEFAULT '',
    raw_video_path          VARCHAR(512) DEFAULT '',
    upscaled_video_path     VARCHAR(512) DEFAULT '',
    audio_tts_path          VARCHAR(512) DEFAULT '',
    sfx_path                VARCHAR(512) DEFAULT '',
    revision                INTEGER      NOT NULL DEFAULT 1,
    status                  VARCHAR(32)  NOT NULL DEFAULT 'PENDING',
    created_at              TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at              TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE,
    FOREIGN KEY (cast_id)    REFERENCES project_actor_casts(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS render_tasks (
    id                      VARCHAR(36)  PRIMARY KEY,
    shot_id                 VARCHAR(36)  DEFAULT NULL,
    episode_id              VARCHAR(36)  DEFAULT NULL,
    task_type               VARCHAR(32)  NOT NULL,
    priority                INTEGER      NOT NULL DEFAULT 100,
    status                  VARCHAR(32)  NOT NULL DEFAULT 'QUEUED',
    progress                INTEGER      NOT NULL DEFAULT 0,
    error_message           TEXT         DEFAULT '',
    retry_count             INTEGER      NOT NULL DEFAULT 0,
    payload_json            TEXT         NOT NULL DEFAULT '{}',
    created_at              TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at              TIMESTAMP    DEFAULT NULL,
    finished_at             TIMESTAMP    DEFAULT NULL,
    FOREIGN KEY (shot_id)    REFERENCES shots(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_render_tasks_queue ON render_tasks(status, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_shots_episode_seq  ON shots(episode_id, sequence_order);
