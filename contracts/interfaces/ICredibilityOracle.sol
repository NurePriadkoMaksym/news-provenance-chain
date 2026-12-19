// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title Interface of the model score registry
interface ICredibilityOracle {
    /// @notice Score of one article produced by a registered model version.
    struct Score {
        uint8 fakeProbability;
        uint32 versionId;
        uint64 submittedAt;
        address oracle;
        bytes32 inputHash;
        bytes32 explanationDigest;
    }

    /// @notice Returns the score of an article; reverts if there is none.
    function getScore(uint256 articleId) external view returns (Score memory);

    /// @notice True if the article already has a score.
    function hasScore(uint256 articleId) external view returns (bool);
}
