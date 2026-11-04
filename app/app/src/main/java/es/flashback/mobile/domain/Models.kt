package es.flashback.mobile.domain

import es.flashback.mobile.data.remote.*
import kotlinx.serialization.Serializable

@Serializable data class ReplicaMeta(val serverId: String, val activeGeneration: String, val cursor: String, val parameters: Parameters, val daily_usage: DailyUsage, val generated_at: String, val syncedAt: String)
@Serializable data class Bootstrap(val serverId: String, val generation: String, val phase: String = "bootstrap", val cursor: String? = null, val pages: Int = 0, val records: Int = 0)
@Serializable data class Criteria(val mode: String = "auto", val courseSlugs: List<String> = emptyList(), val groupIds: List<Long> = emptyList(), val limit: Int = 20)
@Serializable data class Option(val id: String, val text: String)
@Serializable data class SessionItem(val question: Question, val revision: Long, val courseName: String, val groupName: String, val groupId: Long, val options: List<Option>, val correctOptionId: String = "correct", val isNew: Boolean, val elapsedMs: Long = 0, val selectedOptionId: String? = null, val reviewId: String? = null, val correct: Boolean? = null, val skipped: String? = null)
@Serializable data class ReviewSession(val id: String, val serverId: String, val criteria: Criteria, val items: List<SessionItem>, val current: Int = 0, val state: String = "active", val createdAt: String, val updatedAt: String)
data class Usage(val today: String, val reviews: Long, val newQuestions: Long, val dailyRemaining: Long, val newRemaining: Long, val provisional: Boolean, val localReviews: Int)
data class Plan(val items: List<SessionItem>, val usage: Usage, val invalid: Int, val due: Int, val fresh: Int)
