// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {IProvenanceRegistry} from "../interfaces/IProvenanceRegistry.sol";
import {ICredibilityOracle} from "../interfaces/ICredibilityOracle.sol";

/// @title First version of round and stake storage, kept only for the gas comparison
/// @notice Same checks and external calls as VerificationMarket.openRound / stake, but Round and Stake
///         use full 256-bit fields (10 + 4 slots instead of 4 + 1).
contract MarketUnoptimized is Pausable {
    struct Round {
        uint256 deadline;
        uint256 agreeCount;
        uint256 disagreeCount;
        uint256 outcome;
        bool finalized;
        bool articleCredible;
        uint256 agreePool;
        uint256 disagreePool;
        uint256 agreeWeight;
        uint256 disagreeWeight;
        uint256 slashedPool;
    }

    struct Stake {
        uint256 amount;
        uint256 weight;
        uint256 side;
        bool claimed;
    }

    IProvenanceRegistry public immutable registry;
    ICredibilityOracle public immutable oracle;
    uint256 public immutable minStake;
    uint256 public immutable votingPeriod;

    mapping(uint256 => uint256) public roundCount;
    mapping(uint256 => mapping(uint256 => Round)) private _rounds;
    mapping(uint256 => mapping(uint256 => mapping(address => Stake))) private _stakes;
    mapping(address => uint256) public correct;
    mapping(address => uint256) public wrong;

    event RoundOpened(uint256 indexed articleId, uint256 indexed roundId, uint256 deadline);
    event Staked(uint256 indexed articleId, uint256 indexed roundId, address indexed verifier, uint256 side, uint256 amount, uint256 weight);

    error ScoreNotAvailable(uint256 articleId);
    error RoundAlreadyOpen(uint256 articleId);
    error RoundNotOpen(uint256 articleId);
    error StakeTooSmall(uint256 amount, uint256 minStake);
    error AlreadyStaked(address verifier);
    error InvalidSide();
    error VotingClosed(uint256 deadline);

    constructor(IProvenanceRegistry registry_, ICredibilityOracle oracle_, uint256 minStake_, uint256 votingPeriod_) {
        registry = registry_;
        oracle = oracle_;
        minStake = minStake_;
        votingPeriod = votingPeriod_;
    }

    function openRound(uint256 articleId) external whenNotPaused returns (uint256 roundId) {
        if (!oracle.hasScore(articleId)) revert ScoreNotAvailable(articleId);
        uint256 current = roundCount[articleId];
        if (current != 0 && !_rounds[articleId][current].finalized) revert RoundAlreadyOpen(articleId);
        roundId = current + 1;
        roundCount[articleId] = roundId;
        _rounds[articleId][roundId].deadline = block.timestamp + votingPeriod;
        emit RoundOpened(articleId, roundId, block.timestamp + votingPeriod);
        registry.setStatus(articleId, IProvenanceRegistry.ArticleStatus.UnderReview);
    }

    function stake(uint256 articleId, uint256 side) external payable whenNotPaused {
        if (side == 0 || side > 2) revert InvalidSide();
        uint256 roundId = roundCount[articleId];
        if (roundId == 0 || _rounds[articleId][roundId].finalized) revert RoundNotOpen(articleId);
        if (block.timestamp >= _rounds[articleId][roundId].deadline) revert VotingClosed(_rounds[articleId][roundId].deadline);
        if (msg.value < minStake) revert StakeTooSmall(msg.value, minStake);
        if (_stakes[articleId][roundId][msg.sender].amount != 0) revert AlreadyStaked(msg.sender);
        uint256 k = 10_000 + correct[msg.sender] * 500 - wrong[msg.sender] * 500;
        uint256 weight = (msg.value * k) / 10_000;
        _stakes[articleId][roundId][msg.sender] = Stake(msg.value, weight, side, false);
        if (side == 1) {
            _rounds[articleId][roundId].agreePool += msg.value;
            _rounds[articleId][roundId].agreeWeight += weight;
            _rounds[articleId][roundId].agreeCount += 1;
        } else {
            _rounds[articleId][roundId].disagreePool += msg.value;
            _rounds[articleId][roundId].disagreeWeight += weight;
            _rounds[articleId][roundId].disagreeCount += 1;
        }
        emit Staked(articleId, roundId, msg.sender, side, msg.value, weight);
    }
}
