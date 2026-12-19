// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {SafeCast} from "@openzeppelin/contracts/utils/math/SafeCast.sol";
import {IProvenanceRegistry} from "./interfaces/IProvenanceRegistry.sol";
import {ICredibilityOracle} from "./interfaces/ICredibilityOracle.sol";

/// @title Verification market
/// @notice Verifiers stake ETH on agreeing or disagreeing with the model score. After the deadline the side
///         with the larger total weight wins. Losers lose SLASH_BPS of their stake, which is shared among
///         the winners in proportion to their weight. All payouts are pulled by the verifiers themselves.
/// @dev Vote weight = stake * k / 10000, where k = 10000 + (correct - wrong) * 500, clamped to [5000, 20000].
///      Verifier statistics are updated lazily when the verifier claims, so finalize has no loops.
contract VerificationMarket is AccessControl, Pausable, ReentrancyGuard {
    using SafeCast for uint256;

    /// @notice Share of a losing stake that is slashed, in basis points (50 %).
    uint16 public constant SLASH_BPS = 5000;
    /// @notice Reputation change of the publisher when the article is confirmed credible / fake.
    int64 public constant CREDIBLE_DELTA = 10;
    int64 public constant FAKE_DELTA = -20;
    /// @notice Reputation factor bounds in basis points (1.0 = 10000).
    uint256 public constant K_BASE = 10_000;
    uint256 public constant K_MIN = 5_000;
    uint256 public constant K_MAX = 20_000;
    uint256 public constant K_STEP = 500;
    /// @notice Model score at or above which the model considers the article fake.
    uint8 public constant FAKE_THRESHOLD = 50;

    enum Side {
        None,
        Agree,
        Disagree
    }

    /// @notice Verification round, packed into four slots.
    struct Round {
        uint64 deadline;
        uint32 agreeCount;
        uint32 disagreeCount;
        Side outcome;
        bool finalized;
        bool articleCredible;
        uint128 agreePool;
        uint128 disagreePool;
        uint128 agreeWeight;
        uint128 disagreeWeight;
        uint128 slashedPool;
    }

    /// @notice One stake, packed into one slot.
    struct Stake {
        uint96 amount;
        uint128 weight;
        Side side;
        bool claimed;
    }

    /// @notice Past results of a verifier, input of the reputation factor.
    struct VerifierStats {
        uint32 correct;
        uint32 wrong;
    }

    IProvenanceRegistry public immutable registry;
    ICredibilityOracle public immutable oracle;
    /// @notice Minimum stake in wei.
    uint256 public immutable minStake;
    /// @notice Duration of a voting round in seconds.
    uint64 public immutable votingPeriod;

    /// @notice Number of rounds opened for an article (round ids start from 1).
    mapping(uint256 => uint32) public roundCount;
    mapping(uint256 => mapping(uint32 => Round)) private _rounds;
    mapping(uint256 => mapping(uint32 => mapping(address => Stake))) private _stakes;
    mapping(address => VerifierStats) private _stats;

    event RoundOpened(uint256 indexed articleId, uint32 indexed roundId, uint64 deadline);
    event Staked(uint256 indexed articleId, uint32 indexed roundId, address indexed verifier, Side side, uint256 amount, uint256 weight);
    event StakeWithdrawn(uint256 indexed articleId, uint32 indexed roundId, address indexed verifier, uint256 amount);
    event RoundFinalized(
        uint256 indexed articleId,
        uint32 indexed roundId,
        Side outcome,
        bool articleCredible,
        uint256 agreeWeight,
        uint256 disagreeWeight
    );
    event StakeSlashed(uint256 indexed articleId, uint32 indexed roundId, address indexed verifier, uint256 amount);
    event RewardClaimed(uint256 indexed articleId, uint32 indexed roundId, address indexed verifier, uint256 amount);

    error ScoreNotAvailable(uint256 articleId);
    error RoundAlreadyOpen(uint256 articleId);
    error RoundNotOpen(uint256 articleId);
    error RoundNotFound(uint256 articleId, uint32 roundId);
    error RoundNotFinalized(uint256 articleId, uint32 roundId);
    error StakeTooSmall(uint256 amount, uint256 minStake);
    error AlreadyStaked(address verifier);
    error InvalidSide();
    error VotingClosed(uint64 deadline);
    error VotingNotFinished(uint64 deadline);
    error OppositeSideHasStakes();
    error NothingToClaim();
    error AlreadyClaimed();
    error TransferFailed();
    error InvalidParameters();

    /// @param admin Receives DEFAULT_ADMIN_ROLE (pause).
    /// @param registry_ ProvenanceRegistry address.
    /// @param oracle_ CredibilityOracle address.
    /// @param minStake_ Minimum stake in wei.
    /// @param votingPeriod_ Round duration in seconds, at least 60.
    constructor(
        address admin,
        IProvenanceRegistry registry_,
        ICredibilityOracle oracle_,
        uint256 minStake_,
        uint64 votingPeriod_
    ) {
        if (admin == address(0) || address(registry_) == address(0) || address(oracle_) == address(0)) {
            revert InvalidParameters();
        }
        if (minStake_ == 0 || votingPeriod_ < 60) revert InvalidParameters();
        registry = registry_;
        oracle = oracle_;
        minStake = minStake_;
        votingPeriod = votingPeriod_;
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
    }

    /// @notice Opens a verification round for a scored or previously unverified article. Anyone can call it.
    /// @param articleId Article identifier.
    /// @return roundId Identifier of the new round.
    function openRound(uint256 articleId) external whenNotPaused returns (uint32 roundId) {
        if (!oracle.hasScore(articleId)) revert ScoreNotAvailable(articleId);
        uint32 current = roundCount[articleId];
        if (current != 0 && !_rounds[articleId][current].finalized) revert RoundAlreadyOpen(articleId);

        roundId = current + 1;
        roundCount[articleId] = roundId;
        uint64 deadline = uint64(block.timestamp) + votingPeriod;
        _rounds[articleId][roundId].deadline = deadline;
        emit RoundOpened(articleId, roundId, deadline);
        // The registry enforces the state machine: Scored|Unverified -> UnderReview.
        registry.setStatus(articleId, IProvenanceRegistry.ArticleStatus.UnderReview);
    }

    /// @notice Stakes ETH on agreeing (Agree) or disagreeing (Disagree) with the model score.
    /// @param articleId Article identifier.
    /// @param side Agree or Disagree.
    function stake(uint256 articleId, Side side) external payable whenNotPaused {
        if (side == Side.None) revert InvalidSide();
        (uint32 roundId, Round storage round) = _openRound(articleId);
        if (msg.value < minStake) revert StakeTooSmall(msg.value, minStake);
        Stake storage position = _stakes[articleId][roundId][msg.sender];
        if (position.amount != 0) revert AlreadyStaked(msg.sender);

        uint96 amount = msg.value.toUint96();
        uint128 weight = ((msg.value * reputationFactor(msg.sender)) / K_BASE).toUint128();
        _stakes[articleId][roundId][msg.sender] = Stake({amount: amount, weight: weight, side: side, claimed: false});
        if (side == Side.Agree) {
            round.agreePool += amount;
            round.agreeWeight += weight;
            ++round.agreeCount;
        } else {
            round.disagreePool += amount;
            round.disagreeWeight += weight;
            ++round.disagreeCount;
        }
        emit Staked(articleId, roundId, msg.sender, side, amount, weight);
    }

    /// @notice Withdraws a stake before the deadline while nobody has staked on the opposite side.
    /// @param articleId Article identifier.
    function withdrawStake(uint256 articleId) external nonReentrant {
        (uint32 roundId, Round storage round) = _openRound(articleId);
        Stake memory position = _stakes[articleId][roundId][msg.sender];
        if (position.amount == 0) revert NothingToClaim();
        uint32 opposite = position.side == Side.Agree ? round.disagreeCount : round.agreeCount;
        if (opposite != 0) revert OppositeSideHasStakes();

        if (position.side == Side.Agree) {
            round.agreePool -= position.amount;
            round.agreeWeight -= position.weight;
            --round.agreeCount;
        } else {
            round.disagreePool -= position.amount;
            round.disagreeWeight -= position.weight;
            --round.disagreeCount;
        }
        delete _stakes[articleId][roundId][msg.sender];
        emit StakeWithdrawn(articleId, roundId, msg.sender, position.amount);
        _send(msg.sender, position.amount);
    }

    /// @notice Closes the current round after the deadline. Anyone can call it.
    ///         One-sided, empty or tied rounds end as Unverified and every stake is returned in full.
    /// @param articleId Article identifier.
    function finalize(uint256 articleId) external {
        uint32 roundId = roundCount[articleId];
        if (roundId == 0) revert RoundNotOpen(articleId);
        Round storage round = _rounds[articleId][roundId];
        if (round.finalized) revert RoundNotOpen(articleId);
        if (block.timestamp < round.deadline) revert VotingNotFinished(round.deadline);
        round.finalized = true;

        IProvenanceRegistry.ArticleStatus status = IProvenanceRegistry.ArticleStatus.Unverified;
        bool oneSided = round.agreeCount == 0 || round.disagreeCount == 0;
        if (!oneSided && round.agreeWeight != round.disagreeWeight) {
            Side outcome = round.agreeWeight > round.disagreeWeight ? Side.Agree : Side.Disagree;
            bool modelSaysFake = oracle.getScore(articleId).fakeProbability >= FAKE_THRESHOLD;
            bool credible = outcome == Side.Agree ? !modelSaysFake : modelSaysFake;
            uint256 loserPool = outcome == Side.Agree ? round.disagreePool : round.agreePool;
            round.outcome = outcome;
            round.articleCredible = credible;
            round.slashedPool = ((loserPool * SLASH_BPS) / K_BASE).toUint128();
            status = credible ? IProvenanceRegistry.ArticleStatus.ConfirmedCredible : IProvenanceRegistry.ArticleStatus.ConfirmedFake;
        }

        emit RoundFinalized(articleId, roundId, round.outcome, round.articleCredible, round.agreeWeight, round.disagreeWeight);
        registry.setStatus(articleId, status);
        if (round.outcome != Side.None) {
            address publisher = registry.getArticle(articleId).publisher;
            registry.updateReputation(publisher, round.articleCredible ? CREDIBLE_DELTA : FAKE_DELTA);
        }
    }

    /// @notice Verifier takes the stake back with the reward (winner), minus the slashed part (loser),
    ///         or in full (Unverified round). Also updates the verifier statistics.
    /// @param articleId Article identifier.
    /// @param roundId Round identifier.
    function claimReward(uint256 articleId, uint32 roundId) external nonReentrant {
        Round storage round = _rounds[articleId][roundId];
        if (roundId == 0 || roundId > roundCount[articleId]) revert RoundNotFound(articleId, roundId);
        if (!round.finalized) revert RoundNotFinalized(articleId, roundId);
        Stake storage position = _stakes[articleId][roundId][msg.sender];
        uint256 amount = position.amount;
        if (amount == 0) revert NothingToClaim();
        if (position.claimed) revert AlreadyClaimed();
        position.claimed = true;

        uint256 payout = amount;
        if (round.outcome != Side.None) {
            VerifierStats storage stats = _stats[msg.sender];
            if (position.side == round.outcome) {
                uint256 winnerWeight = round.outcome == Side.Agree ? round.agreeWeight : round.disagreeWeight;
                payout += (uint256(round.slashedPool) * position.weight) / winnerWeight;
                ++stats.correct;
            } else {
                // rounding up keeps the contract solvent: the sum of slashes is never below slashedPool
                uint256 slashed = (amount * SLASH_BPS + K_BASE - 1) / K_BASE;
                payout -= slashed;
                ++stats.wrong;
                emit StakeSlashed(articleId, roundId, msg.sender, slashed);
            }
        }
        emit RewardClaimed(articleId, roundId, msg.sender, payout);
        _send(msg.sender, payout);
    }

    /// @notice Emergency stop: new rounds and stakes are not accepted. Finalizing and claiming stay available.
    function pause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _pause();
    }

    /// @notice Lifts the emergency stop.
    function unpause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _unpause();
    }

    // ------------------------------------------------------------- views

    /// @notice Reputation factor of a verifier in basis points: 10000 + (correct - wrong) * 500, within [5000, 20000].
    function reputationFactor(address verifier) public view returns (uint256) {
        VerifierStats memory s = _stats[verifier];
        if (s.correct >= s.wrong) {
            uint256 k = K_BASE + uint256(s.correct - s.wrong) * K_STEP;
            return k > K_MAX ? K_MAX : k;
        }
        uint256 down = uint256(s.wrong - s.correct) * K_STEP;
        return down >= K_BASE - K_MIN ? K_MIN : K_BASE - down;
    }

    /// @notice Returns a round of an article.
    function getRound(uint256 articleId, uint32 roundId) external view returns (Round memory) {
        if (roundId == 0 || roundId > roundCount[articleId]) revert RoundNotFound(articleId, roundId);
        return _rounds[articleId][roundId];
    }

    /// @notice Returns the stake of a verifier in a round.
    function getStake(uint256 articleId, uint32 roundId, address verifier) external view returns (Stake memory) {
        return _stakes[articleId][roundId][verifier];
    }

    /// @notice Returns past results of a verifier.
    function getStats(address verifier) external view returns (VerifierStats memory) {
        return _stats[verifier];
    }

    // ------------------------------------------------------------- internal

    function _openRound(uint256 articleId) internal view returns (uint32 roundId, Round storage round) {
        roundId = roundCount[articleId];
        if (roundId == 0) revert RoundNotOpen(articleId);
        round = _rounds[articleId][roundId];
        if (round.finalized) revert RoundNotOpen(articleId);
        if (block.timestamp >= round.deadline) revert VotingClosed(round.deadline);
    }

    function _send(address to, uint256 amount) internal {
        (bool ok,) = payable(to).call{value: amount}("");
        if (!ok) revert TransferFailed();
    }
}
