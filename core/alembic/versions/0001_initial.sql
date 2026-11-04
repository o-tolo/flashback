CREATE TABLE course_tags (
	course_id INTEGER NOT NULL, 
	tag_id INTEGER NOT NULL, 
	PRIMARY KEY (course_id, tag_id), 
	FOREIGN KEY(course_id) REFERENCES courses (id) ON DELETE CASCADE, 
	FOREIGN KEY(tag_id) REFERENCES tags (id) ON DELETE CASCADE
);

CREATE TABLE courses (
	id INTEGER NOT NULL, 
	slug VARCHAR NOT NULL, 
	name VARCHAR NOT NULL, 
	description TEXT NOT NULL, 
	review_group_id INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(review_group_id) REFERENCES review_groups (id)
);

CREATE TABLE document_chunks (
	id INTEGER NOT NULL, 
	document_id INTEGER NOT NULL, 
	ordinal INTEGER NOT NULL, 
	heading_path VARCHAR NOT NULL, 
	content TEXT NOT NULL, 
	content_hash VARCHAR(64) NOT NULL, 
	embedded_at DATETIME, 
	retired_at DATETIME, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (document_id, ordinal), 
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE TABLE documents (
	id INTEGER NOT NULL, 
	course_id INTEGER NOT NULL, 
	relative_path VARCHAR NOT NULL, 
	language VARCHAR(2) NOT NULL, 
	content_hash VARCHAR(64) NOT NULL, 
	deleted_at DATETIME, 
	projection_dirty BOOLEAN DEFAULT '0' NOT NULL, 
	projection_error TEXT, 
	chunker_version INTEGER DEFAULT '1' NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (course_id, relative_path), 
	FOREIGN KEY(course_id) REFERENCES courses (id) ON DELETE CASCADE
);

CREATE TABLE jobs (
	id INTEGER NOT NULL, 
	type VARCHAR NOT NULL, 
	course_id INTEGER, 
	chunk_id INTEGER, 
	payload JSON NOT NULL, 
	status VARCHAR NOT NULL, 
	priority INTEGER NOT NULL, 
	claimed_by VARCHAR, 
	lease_expires_at DATETIME, 
	attempts INTEGER NOT NULL, 
	error TEXT, 
	invalidated_at DATETIME, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(course_id) REFERENCES courses (id) ON DELETE CASCADE, 
	FOREIGN KEY(chunk_id) REFERENCES document_chunks (id) ON DELETE SET NULL
);

CREATE TABLE judge_decisions (
	id INTEGER NOT NULL, 
	kind VARCHAR NOT NULL, 
	question_id VARCHAR(36) NOT NULL, 
	related_question_id VARCHAR(36), 
	verdict VARCHAR NOT NULL, 
	reasoning TEXT NOT NULL, 
	job_id INTEGER, 
	reverted BOOLEAN NOT NULL, 
	previous_status VARCHAR, 
	previous_source_suspended BOOLEAN, 
	reverted_at DATETIME, 
	question_content_hash VARCHAR(64), 
	related_content_hash VARCHAR(64), 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE, 
	FOREIGN KEY(related_question_id) REFERENCES questions (id) ON DELETE SET NULL, 
	FOREIGN KEY(job_id) REFERENCES jobs (id) ON DELETE SET NULL
);

CREATE TABLE question_states (
	question_id VARCHAR(36) NOT NULL, 
	stability FLOAT NOT NULL, 
	difficulty FLOAT NOT NULL, 
	due DATETIME, 
	state VARCHAR NOT NULL, 
	reps INTEGER NOT NULL, 
	lapses INTEGER NOT NULL, 
	last_review DATETIME, 
	PRIMARY KEY (question_id), 
	FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE
);

CREATE TABLE questions (
	id VARCHAR(36) NOT NULL, 
	course_id INTEGER NOT NULL, 
	chunk_id INTEGER, 
	source_document_id INTEGER, 
	source_suspended BOOLEAN DEFAULT '0' NOT NULL, 
	type VARCHAR NOT NULL, 
	payload JSON NOT NULL, 
	status VARCHAR NOT NULL, 
	embedded_at DATETIME, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(course_id) REFERENCES courses (id) ON DELETE CASCADE, 
	FOREIGN KEY(chunk_id) REFERENCES document_chunks (id) ON DELETE SET NULL, 
	FOREIGN KEY(source_document_id) REFERENCES documents (id) ON DELETE SET NULL
);

CREATE TABLE review_groups (
	id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT, 
	name VARCHAR NOT NULL, 
	weight FLOAT NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	CONSTRAINT positive_group_weight CHECK (weight > 0), 
	UNIQUE (name)
);

CREATE TABLE review_logs (
	id VARCHAR(36) NOT NULL, 
	question_id VARCHAR(36) NOT NULL, 
	rating VARCHAR NOT NULL, 
	correct BOOLEAN NOT NULL, 
	elapsed_ms INTEGER NOT NULL, 
	reviewed_at DATETIME NOT NULL, 
	received_at DATETIME NOT NULL, 
	scheduler_version VARCHAR DEFAULT 'flashback-fsrs-5-v1' NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE
);

CREATE TABLE sync_changes (
	seq INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT, 
	entity VARCHAR NOT NULL, 
	entity_id VARCHAR NOT NULL, 
	operation VARCHAR NOT NULL, 
	payload JSON
);

CREATE TABLE sync_meta (
	id INTEGER NOT NULL, 
	epoch VARCHAR NOT NULL, 
	secret VARCHAR NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE tags (
	id INTEGER NOT NULL, 
	name VARCHAR NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (name)
);

CREATE UNIQUE INDEX ix_courses_slug ON courses (slug);

CREATE INDEX ix_document_chunks_document_id ON document_chunks (document_id);

CREATE INDEX ix_documents_course_id ON documents (course_id);

CREATE INDEX ix_jobs_lease_expires_at ON jobs (lease_expires_at);

CREATE INDEX ix_jobs_priority ON jobs (priority);

CREATE INDEX ix_jobs_status ON jobs (status);

CREATE INDEX ix_judge_decisions_question_id ON judge_decisions (question_id);

CREATE INDEX ix_question_states_due ON question_states (due);

CREATE INDEX ix_questions_course_id ON questions (course_id);

CREATE INDEX ix_questions_source_document_id ON questions (source_document_id);

CREATE INDEX ix_questions_status ON questions (status);

CREATE INDEX ix_review_logs_question_id ON review_logs (question_id);

CREATE INDEX ix_sync_entity_seq ON sync_changes(entity,entity_id,seq);
