from dataclasses import replace

from app.domain.enums import CloseReason, Gender, GenderPolicy, PlayType
from app.domain.errors import DomainError
from app.domain.ports import Clock, UnitOfWork
from app.domain.time_rules import is_valid_time_window
from app.features.discovery.contracts import (
    CreateMatchingInput,
    DiscoveryRepository,
    MatchingCandidate,
    MatchingFilter,
    MatchingRepository,
    MatchingRequestRecord,
    MatchingResult,
    MatchingSuggestion,
    Page,
    PlayerSummary,
    SessionFilter,
    SuggestedMember,
    VenueFilter,
)

CAPACITY = {PlayType.SINGLES: 2, PlayType.DOUBLES: 4}
MAX_RANK_SPREAD = 2


def policy_allows(policy: GenderPolicy, gender: Gender) -> bool:
    if policy == GenderPolicy.ANY:
        return True
    if policy == GenderPolicy.MALE_ONLY:
        return gender == Gender.MALE
    return gender == Gender.FEMALE


def fee_for(gender: Gender, fee_male_vnd: int, fee_female_vnd: int) -> int:
    return fee_male_vnd if gender == Gender.MALE else fee_female_vnd


_MALE_BIT = 1
_FEMALE_BIT = 2


def _gender_bit(gender: Gender) -> int:
    return _MALE_BIT if gender == Gender.MALE else _FEMALE_BIT


def _merge_policy(current: GenderPolicy, incoming: GenderPolicy) -> GenderPolicy | None:
    if current == GenderPolicy.ANY:
        return incoming
    if incoming == GenderPolicy.ANY or current == incoming:
        return current
    return None


def _mask_satisfies_policy(gender_mask: int, policy: GenderPolicy) -> bool:
    if policy == GenderPolicy.MALE_ONLY:
        return (gender_mask & _FEMALE_BIT) == 0
    if policy == GenderPolicy.FEMALE_ONLY:
        return (gender_mask & _MALE_BIT) == 0
    return True


def find_group(
    caller: PlayerSummary,
    caller_request: MatchingRequestRecord,
    candidates: list[MatchingCandidate],
) -> MatchingSuggestion | None:
    capacity = CAPACITY[caller_request.play_type]
    need = capacity - 1
    fee_male = caller_request.proposed_fee_male_vnd
    fee_female = caller_request.proposed_fee_female_vnd

    if caller.gender not in (Gender.MALE, Gender.FEMALE):
        return None
    if not policy_allows(caller_request.gender_policy, caller.gender):
        return None
    if fee_for(caller.gender, fee_male, fee_female) > caller_request.budget_max_vnd:
        return None

    eligible = [
        (c.player, c.request)
        for c in candidates
        if c.player.gender in (Gender.MALE, Gender.FEMALE)
        and abs(c.player.skill_level - caller.skill_level) <= MAX_RANK_SPREAD
        and policy_allows(caller_request.gender_policy, c.player.gender)
        and policy_allows(c.request.gender_policy, caller.gender)
        and policy_allows(c.request.gender_policy, c.player.gender)
        and fee_for(c.player.gender, fee_male, fee_female) <= c.request.budget_max_vnd
    ]
    if len(eligible) < need:
        return None

    eligible.sort(key=lambda m: (m[1].created_at, m[1].id))

    # dp[k]: (min_rank, max_rank, gender_mask, policy_req) -> tuple chỉ số nhỏ nhất theo từ điển.
    dp: list[dict[tuple[int, int, int, GenderPolicy], tuple[int, ...]]] = [{} for _ in range(need)]
    init_state = (
        caller.skill_level,
        caller.skill_level,
        _gender_bit(caller.gender),
        caller_request.gender_policy,
    )
    dp[0][init_state] = ()
    best_indices: tuple[int, ...] | None = None

    for idx, (player, request) in enumerate(eligible):
        rank = player.skill_level
        gbit = _gender_bit(player.gender)
        req_policy = request.gender_policy
        improved = False

        for k in range(need - 1, -1, -1):
            layer = dp[k]
            if not layer:
                continue
            cutoff = best_indices[:k] if best_indices is not None else None
            next_layer = dp[k + 1] if k + 1 < need else None

            for (min_r, max_r, gmask, policy_req), prefix in layer.items():
                if cutoff is not None and prefix >= cutoff:
                    continue

                new_min = min_r if min_r < rank else rank
                new_max = max_r if max_r > rank else rank
                if new_max - new_min > MAX_RANK_SPREAD:
                    continue

                merged_policy = _merge_policy(policy_req, req_policy)
                if merged_policy is None:
                    continue

                new_mask = gmask | gbit
                if not _mask_satisfies_policy(new_mask, merged_policy):
                    continue

                candidate_tuple = (*prefix, idx)
                if next_layer is None:
                    if best_indices is None or candidate_tuple < best_indices:
                        best_indices = candidate_tuple
                        improved = True
                else:
                    new_state = (new_min, new_max, new_mask, merged_policy)
                    existing = next_layer.get(new_state)
                    if existing is None or candidate_tuple < existing:
                        next_layer[new_state] = candidate_tuple

        if improved and best_indices is not None:
            for k in range(need):
                cutoff = best_indices[:k]
                dp[k] = {state: prefix for state, prefix in dp[k].items() if prefix < cutoff}
            if not any(dp):
                break

    if best_indices is None:
        return None

    group = [(caller, caller_request), *(eligible[i] for i in best_indices)]
    return build_suggestion(group, caller_request, capacity)


def build_suggestion(
    group: list[tuple[PlayerSummary, MatchingRequestRecord]],
    caller_request: MatchingRequestRecord,
    capacity: int,
) -> MatchingSuggestion:
    members = [
        SuggestedMember(
            id=player.id,
            display_name=player.display_name,
            skill_level=player.skill_level,
            gender=player.gender,
            estimated_fee_vnd=fee_for(
                player.gender,
                caller_request.proposed_fee_male_vnd,
                caller_request.proposed_fee_female_vnd,
            ),
        )
        for player, _ in group
    ]
    return MatchingSuggestion(
        venue_id=caller_request.venue_id,
        play_type=caller_request.play_type,
        capacity=capacity,
        starts_at=caller_request.starts_at,
        ends_at=caller_request.ends_at,
        proposed_fee_male_vnd=caller_request.proposed_fee_male_vnd,
        proposed_fee_female_vnd=caller_request.proposed_fee_female_vnd,
        members=members,
        requires_confirmation=True,
    )


class DiscoveryService:
    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        discovery_repo: DiscoveryRepository,
        matching_repo: MatchingRepository,
    ) -> None:
        self._uow = uow
        self._clock = clock
        self._discovery = discovery_repo
        self._matching = matching_repo

    def search_venues(self, filt: VenueFilter) -> Page:
        with self._uow.read():
            return self._discovery.find_venues(filt)

    def search_sessions(self, filt: SessionFilter, viewer_id: int | None) -> Page:
        if filt.host_me and viewer_id is None:
            raise DomainError(
                "UNAUTHORIZED",
                "Đăng nhập để xem các kèo của bạn.",
            )

        with self._uow.read():
            now = self._clock.now()

            if filt.host_me:
                filt = replace(
                    filt,
                    now=now,
                    host_user_id=viewer_id,
                    only_listable=False,
                    only_available=False,
                )
            else:
                filt = replace(filt, now=now, host_user_id=None)
            return self._discovery.find_sessions(filt)

    def create_matching_request(
        self, actor_user_id: int, data: CreateMatchingInput
    ) -> MatchingResult:

        with self._uow.write():
            now = self._clock.now()
            caller = self._matching.get_user(actor_user_id)

            if caller is None:
                raise DomainError("UNAUTHORIZED", "Tài khoản không tồn tại")

            if caller.gender not in (Gender.MALE, Gender.FEMALE):
                raise DomainError("PROFILE_INCOMPLETE", "Hồ sơ chưa có giới tính")

            venue = self._matching.get_venue(data.venue_id)
            if venue is None:
                raise DomainError("VENUE_NOT_FOUND", "Không tìm thấy sân")

            if not venue.is_active:
                raise DomainError("VENUE_INACTIVE", "Sân không hoạt động")

            if not is_valid_time_window(data.starts_at, data.ends_at, now):
                raise DomainError("INVALID_TIME_WINDOW", "Thời gian không hợp lệ")

            if not policy_allows(data.gender_policy, caller.gender):
                raise DomainError("ELIGIBILITY_MISMATCH", "Hồ sơ không đáp ứng policy giới tính")

            my_fee = fee_for(
                caller.gender,
                data.proposed_fee_male_vnd,
                data.proposed_fee_female_vnd,
            )
            if my_fee > data.budget_max_vnd:
                raise DomainError("VALIDATION_ERROR", "Phí đề xuất vượt ngân sách của bạn")

            if self._matching.has_accepted_overlap(actor_user_id, data.starts_at, data.ends_at):
                raise DomainError("TIME_CONFLICT", "Đã có lịch ACCEPTED chồng giờ")

            self._matching.close_active_for_user(actor_user_id, CloseReason.REPLACED, now)

            created = self._matching.create(data, actor_user_id, now)

            candidates = self._matching.candidates(
                MatchingFilter(
                    venue_id=data.venue_id,
                    play_type=data.play_type,
                    starts_at=data.starts_at,
                    ends_at=data.ends_at,
                    exclude_user_id=actor_user_id,
                    now=now,
                )
            )
            suggestion = find_group(caller, created, candidates)

            self._uow.commit()
            return MatchingResult(request=created, suggestion=suggestion)
